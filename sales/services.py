import uuid
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from common.utils import generate_receipt_number
from discount.models import Discount, DiscountUsage
from discount.schema import DiscountValidateItem, DiscountValidateRequest
from discount.selectors import invalidate_discount_cache
from discount.services import compute_discount
from inventory.models import InventoryTransaction, Product, TransactionType
from inventory.selectors import invalidate_product_cache
from payments.models import PaymentTransaction
from sales.models import (
    DeliveryStatus,
    DeliveryTracking,
    POSShift,
    PaymentMethod,
    Sale,
    SaleChannel,
    SaleItem,
    SaleItemType,
    SaleStatus,
    SaleTag,
    SaleTagLink,
    ShiftStatus,
)
from services.models import Service
from sales.schema import (
    DeliveryRead,
    DeliveryUpdate,
    POSShiftCloseRequest,
    POSShiftOpenRequest,
    POSShiftRead,
    SaleCreate,
    SaleRead,
    SaleStatusUpdate,
    SaleTagCreate,
    SaleTagRead,
)
from sales.selectors import invalidate_sale_cache, invalidate_sale_tag_cache


async def _get_sale_or_404(session: AsyncSession, sale_id: uuid.UUID) -> Sale:
    stmt = (
        select(Sale)
        .options(
            selectinload(Sale.items),
            selectinload(Sale.tags),
            selectinload(Sale.delivery),
        )
        .where(Sale.id == sale_id)
    )
    sale = (await session.execute(stmt)).scalar_one_or_none()
    if sale is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found"
        )
    return sale


async def _get_sale_by_idempotency_key(
    session: AsyncSession, key: str
) -> Sale | None:
    stmt = (
        select(Sale)
        .options(
            selectinload(Sale.items),
            selectinload(Sale.tags),
            selectinload(Sale.delivery),
        )
        .where(Sale.idempotency_key == key)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _sale_payload_hash(data: SaleCreate) -> str:
    canonical = data.model_dump(mode="json", exclude={"idempotency_key"})
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _idempotent_sale_response(sale: Sale, payload_hash: str) -> CustomResponse:
    if sale.idempotency_payload_hash != payload_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key was already used for a different sale",
        )
    return CustomResponse(
        message="Sale was already synchronized",
        data=SaleRead.model_validate(sale),
        status_code=status.HTTP_200_OK,
    )


async def create_sale_tag(session: AsyncSession, data: SaleTagCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Create a sale tag and invalidate tag list caches."""
    existing = (
        await session.execute(select(SaleTag).where(SaleTag.name == data.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A sale tag with this name already exists",
        )

    tag = SaleTag(**data.model_dump())
    try:
        session.add(tag)
        await session.commit()
        await session.refresh(tag)
    except Exception:
        await session.rollback()
        raise

    await invalidate_sale_tag_cache(cache)
    return CustomResponse(
        message="Sale tag created successfully",
        data=SaleTagRead.model_validate(tag),
        status_code=status.HTTP_201_CREATED,
    )


async def create_sale(session: AsyncSession, data: SaleCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Process POS or e-commerce checkout atomically and deduct inventory stock."""
    if data.channel == SaleChannel.ECOMMERCE and data.customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="customer_id is required for e-commerce sales",
        )

    payload_hash = _sale_payload_hash(data) if data.idempotency_key else None
    if data.idempotency_key:
        existing = await _get_sale_by_idempotency_key(session, data.idempotency_key)
        if existing is not None:
            return _idempotent_sale_response(existing, payload_hash)

    product_ids = list({item.product_id for item in data.items if item.product_id is not None})
    products_by_id: dict[uuid.UUID, Product] = {}
    if product_ids:
        products_list = list(
            (await session.execute(select(Product).where(Product.id.in_(product_ids))))
            .scalars()
            .all()
        )
        products_by_id = {p.id: p for p in products_list}
        if len(products_by_id) != len(product_ids):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more products were not found",
            )

    service_ids = list({item.service_id for item in data.items if item.service_id is not None})
    services_by_id: dict[uuid.UUID, Service] = {}
    if service_ids:
        services_list = list(
            (await session.execute(select(Service).where(Service.id.in_(service_ids))))
            .scalars()
            .all()
        )
        services_by_id = {s.id: s for s in services_list}
        if len(services_by_id) != len(service_ids):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more services were not found",
            )

    # Aggregate requested quantities per product to prevent overselling on duplicate lines.
    requested_qty: dict[uuid.UUID, int] = defaultdict(int)
    for item in data.items:
        if item.product_id is not None:
            requested_qty[item.product_id] += item.quantity

    for pid, qty in requested_qty.items():
        product = products_by_id[pid]
        if not product.is_active and not data.offline_sync:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Product '{product.name}' is not active",
            )
        if product.quantity < qty and not data.offline_sync:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for '{product.name}' (available: {product.quantity})",
            )

    for svc in services_by_id.values():
        if not svc.is_active and not data.offline_sync:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Service '{svc.name}' is not active",
            )

    tags: list[SaleTag] = []
    if data.tag_ids:
        tags = list(
            (await session.execute(select(SaleTag).where(SaleTag.id.in_(data.tag_ids))))
            .scalars()
            .all()
        )
        if len(tags) != len(set(data.tag_ids)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more sale tags were not found",
            )

    sale_items: list[SaleItem] = []
    subtotal = Decimal("0.00")
    for item in data.items:
        if item.product_id is not None:
            product = products_by_id[item.product_id]
            unit_price = item.unit_price if data.offline_sync else product.selling_price
            raw_line = unit_price * item.quantity
            if item.discount_amount > raw_line:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Discount exceeds line total for '{product.name}'",
                )
            line_total = raw_line - item.discount_amount
            subtotal += line_total
            sale_items.append(
                SaleItem(
                    item_type=SaleItemType.PRODUCT,
                    product_id=product.id,
                    product_name=product.name,
                    sku=product.sku,
                    quantity=item.quantity,
                    unit_price=unit_price,
                    cost_price=product.cost_price,
                    discount_amount=item.discount_amount,
                    line_total=line_total,
                )
            )
        else:
            service = services_by_id[item.service_id]
            unit_price = item.unit_price if data.offline_sync else service.price
            raw_line = unit_price * item.quantity
            if item.discount_amount > raw_line:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Discount exceeds line total for '{service.name}'",
                )
            line_total = raw_line - item.discount_amount
            subtotal += line_total
            sale_items.append(
                SaleItem(
                    item_type=SaleItemType.SERVICE,
                    service_id=service.id,
                    product_name=service.name,
                    sku=f"SVC-{str(service.id)[:8].upper()}",
                    quantity=item.quantity,
                    unit_price=unit_price,
                    cost_price=Decimal("0.00"),
                    discount_amount=item.discount_amount,
                    line_total=line_total,
                )
            )

    discount_obj: Discount | None = None
    promo_discount = Decimal("0.00")
    if data.discount_code:
        validate_items = [
            DiscountValidateItem(
                product_id=si.product_id or si.service_id,
                category_id=(
                    products_by_id[si.product_id].category_id
                    if si.product_id is not None
                    else services_by_id[si.service_id].category_id
                ),
                line_total=si.line_total,
            )
            for si in sale_items
        ]
        discount_obj, promo_discount = await compute_discount(
            session,
            DiscountValidateRequest(
                code=data.discount_code,
                channel=data.channel,
                subtotal=subtotal,
                items=validate_items,
            ),
        )

    applied_discount = data.discount_amount + promo_discount
    total_amount = max(Decimal("0.00"), subtotal - applied_discount + data.tax_amount)
    initial_status = SaleStatus.COMPLETED if data.channel == SaleChannel.POS else SaleStatus.PENDING

    change_given = Decimal("0.00")
    if initial_status == SaleStatus.COMPLETED:
        if data.payment_method == PaymentMethod.CASH and data.amount_paid < total_amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Amount paid is less than total amount",
            )
        if data.amount_paid > total_amount:
            change_given = data.amount_paid - total_amount

    prefix = "POS" if data.channel == SaleChannel.POS else "ORD"
    receipt_number = generate_receipt_number(prefix=prefix)

    delivery_obj: DeliveryTracking | None = None
    if data.delivery is not None:
        delivery_payload = data.delivery.model_dump()
        if not delivery_payload.get("tracking_number"):
            delivery_payload["tracking_number"] = generate_receipt_number(prefix="TRK")
        else:
            delivery_payload["tracking_number"] = delivery_payload["tracking_number"].strip().upper()
        delivery_obj = DeliveryTracking(**delivery_payload)

    sale = Sale(
        receipt_number=receipt_number,
        channel=data.channel,
        status=initial_status,
        customer_id=data.customer_id,
        cashier_id=data.cashier_id,
        subtotal=subtotal,
        discount_amount=applied_discount,
        tax_amount=data.tax_amount,
        total_amount=total_amount,
        payment_method=data.payment_method,
        amount_paid=data.amount_paid,
        change_given=change_given,
        notes=data.notes,
        idempotency_key=data.idempotency_key,
        idempotency_payload_hash=payload_hash,
        offline_sync=data.offline_sync,
        client_created_at=data.client_created_at,
        items=sale_items,
        tags=tags,
        delivery=delivery_obj,
    )

    try:
        session.add(sale)
        await session.flush()
        if discount_obj is not None:
            discount_obj.usage_count += 1
            discount_obj.updated_at = datetime.now(timezone.utc)
            session.add(
                DiscountUsage(
                    discount_id=discount_obj.id,
                    sale_id=sale.id,
                    customer_id=sale.customer_id,
                    discount_amount=promo_discount,
                )
            )
        for pid, qty in requested_qty.items():
            product = products_by_id[pid]
            product.quantity -= qty
            product.updated_at = datetime.now(timezone.utc)
            session.add(
                InventoryTransaction(
                    product_id=product.id,
                    quantity=qty,
                    transaction_type=TransactionType.SALE,
                )
            )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        if data.idempotency_key:
            existing = await _get_sale_by_idempotency_key(session, data.idempotency_key)
            if existing is not None:
                return _idempotent_sale_response(existing, payload_hash)
        raise
    except Exception:
        await session.rollback()
        raise

    await invalidate_sale_cache(cache)
    if discount_obj is not None:
        await invalidate_discount_cache(cache, discount_obj.id, code=discount_obj.code)
    for product in products_by_id.values():
        await invalidate_product_cache(cache, product.id, sku=product.sku, barcode=product.barcode)

    created = await _get_sale_or_404(session, sale.id)
    return CustomResponse(
        message="Offline sale synchronized successfully" if data.offline_sync else "Sale recorded successfully",
        data=SaleRead.model_validate(created),
        status_code=status.HTTP_201_CREATED,
    )


async def _restore_sale_stock(session: AsyncSession, sale: Sale) -> list[Product]:
    """Restore inventory stock for product items in a sale."""
    if not sale.items:
        return []
    product_ids = list({item.product_id for item in sale.items if item.product_id is not None})
    if not product_ids:
        return []
    products_list = list(
        (await session.execute(select(Product).where(Product.id.in_(product_ids))))
        .scalars()
        .all()
    )
    products_by_id = {p.id: p for p in products_list}
    restored_products: list[Product] = []
    for item in sale.items:
        if item.product_id is None:
            continue
        product = products_by_id.get(item.product_id)
        if product is not None:
            product.quantity += item.quantity
            product.updated_at = datetime.now(timezone.utc)
            restored_products.append(product)
            session.add(
                InventoryTransaction(
                    product_id=product.id,
                    quantity=item.quantity,
                    transaction_type=TransactionType.RETURN,
                )
            )
    return restored_products


async def update_sale_status(session: AsyncSession, sale_id: uuid.UUID, data: SaleStatusUpdate, cache: CacheBackend | None = None) -> CustomResponse:
    """Transition sale status and restore inventory stock on cancel/refund."""
    sale = await _get_sale_or_404(session, sale_id)
    if sale.status == data.status:
        return CustomResponse(
            message="Sale status unchanged",
            data=SaleRead.model_validate(sale),
            status_code=status.HTTP_200_OK,
        )

    if sale.status in (SaleStatus.CANCELLED, SaleStatus.REFUNDED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot transition a {sale.status.value} sale",
        )

    restoring = data.status in (SaleStatus.CANCELLED, SaleStatus.REFUNDED)
    restored_products = await _restore_sale_stock(session, sale) if restoring else []

    sale.status = data.status
    sale.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_sale_cache(cache, sale.id, receipt_number=sale.receipt_number)
    for product in restored_products:
        await invalidate_product_cache(cache, product.id, sku=product.sku, barcode=product.barcode)

    updated = await _get_sale_or_404(session, sale.id)
    return CustomResponse(
        message="Sale status updated successfully",
        data=SaleRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def delete_sale(
    session: AsyncSession, sale_id: uuid.UUID, cache: CacheBackend | None = None
) -> CustomResponse:
    """Delete a sale and its dependent records, restoring stock if not yet cancelled/refunded."""
    sale = await _get_sale_or_404(session, sale_id)
    receipt_number = sale.receipt_number

    restored_products: list[Product] = []
    if sale.status not in (SaleStatus.CANCELLED, SaleStatus.REFUNDED):
        restored_products = await _restore_sale_stock(session, sale)

    try:
        await session.execute(
            delete(PaymentTransaction).where(PaymentTransaction.sale_id == sale_id)
        )
        await session.execute(
            delete(DiscountUsage).where(DiscountUsage.sale_id == sale_id)
        )
        await session.execute(
            delete(SaleTagLink).where(SaleTagLink.sale_id == sale_id)
        )
        await session.delete(sale)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_sale_cache(cache, sale_id, receipt_number=receipt_number)
    for product in restored_products:
        await invalidate_product_cache(cache, product.id, sku=product.sku, barcode=product.barcode)

    return CustomResponse(
        message="Sale deleted successfully",
        status_code=status.HTTP_200_OK,
    )


async def update_sale_delivery(session: AsyncSession, sale_id: uuid.UUID, data: DeliveryUpdate, cache: CacheBackend | None = None) -> CustomResponse:
    """Update delivery address, tracking number, or shipment status for a sale."""
    sale = await _get_sale_or_404(session, sale_id)
    if sale.delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No delivery record found for this sale",
        )

    updates = data.model_dump(exclude_unset=True)
    if "tracking_number" in updates and updates["tracking_number"]:
        updates["tracking_number"] = updates["tracking_number"].strip().upper()
        if updates["tracking_number"] != sale.delivery.tracking_number:
            existing = (
                await session.execute(
                    select(DeliveryTracking.id).where(
                        DeliveryTracking.tracking_number == updates["tracking_number"]
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Tracking number already exists",
                )

    now = datetime.now(timezone.utc)
    if updates.get("status") == DeliveryStatus.SHIPPED and sale.delivery.shipped_at is None:
        sale.delivery.shipped_at = now
    if updates.get("status") == DeliveryStatus.DELIVERED and sale.delivery.delivered_at is None:
        sale.delivery.delivered_at = now

    for field, value in updates.items():
        setattr(sale.delivery, field, value)
    sale.delivery.updated_at = now

    try:
        await session.commit()
        await session.refresh(sale.delivery)
    except Exception:
        await session.rollback()
        raise

    await invalidate_sale_cache(cache, sale.id, receipt_number=sale.receipt_number)
    return CustomResponse(
        message="Delivery tracking updated successfully",
        data=DeliveryRead.model_validate(sale.delivery),
        status_code=status.HTTP_200_OK,
    )


async def open_pos_shift(session: AsyncSession, data: POSShiftOpenRequest) -> CustomResponse:
    """Open a new POS register shift for a cashier."""
    existing = (
        await session.execute(
            select(POSShift).where(
                POSShift.cashier_id == data.cashier_id,
                POSShift.status == ShiftStatus.OPEN,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cashier already has an open POS shift",
        )

    shift = POSShift(
        cashier_id=data.cashier_id,
        opening_float=data.opening_float,
        notes=data.notes,
    )
    try:
        session.add(shift)
        await session.commit()
        await session.refresh(shift)
    except Exception:
        await session.rollback()
        raise

    return CustomResponse(
        message="POS shift opened successfully",
        data=POSShiftRead.model_validate(shift),
        status_code=status.HTTP_201_CREATED,
    )


async def close_pos_shift(session: AsyncSession, shift_id: uuid.UUID, data: POSShiftCloseRequest) -> CustomResponse:
    """Close an open POS shift and compute expected cash + variance."""
    shift = (
        await session.execute(select(POSShift).where(POSShift.id == shift_id))
    ).scalar_one_or_none()
    if shift is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="POS shift not found")
    if shift.status == ShiftStatus.CLOSED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="POS shift is already closed"
        )

    now = datetime.now(timezone.utc)
    cash_sales = list(
        (
            await session.execute(
                select(Sale)
                .where(Sale.channel == SaleChannel.POS)
                .where(Sale.cashier_id == shift.cashier_id)
                .where(Sale.status == SaleStatus.COMPLETED)
                .where(Sale.payment_method == PaymentMethod.CASH)
                .where(Sale.created_at >= shift.opened_at)
                .where(Sale.created_at <= now)
            )
        )
        .scalars()
        .all()
    )
    cash_total = sum((s.total_amount for s in cash_sales), Decimal("0.00"))
    expected_cash = shift.opening_float + cash_total

    shift.status = ShiftStatus.CLOSED
    shift.closing_cash_counted = data.closing_cash_counted
    shift.expected_cash = expected_cash
    shift.variance = data.closing_cash_counted - expected_cash
    shift.closed_at = now
    if data.notes is not None:
        shift.notes = data.notes
    shift.updated_at = now

    try:
        await session.commit()
        await session.refresh(shift)
    except Exception:
        await session.rollback()
        raise

    return CustomResponse(
        message="POS shift closed successfully",
        data=POSShiftRead.model_validate(shift),
        status_code=status.HTTP_200_OK,
    )
