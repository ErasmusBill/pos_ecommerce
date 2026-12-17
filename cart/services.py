import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from cart.models import Cart, CartItem, CartStatus
from cart.schema import CartCheckoutRequest, CartItemAdd, CartItemUpdate
from cart.selectors import build_cart_read, invalidate_cart_cache
from common.cache import CacheBackend
from common.response import CustomResponse
from inventory.models import Product
from sales.models import SaleChannel
from sales.schema import SaleCreate, SaleItemCreate
from sales.services import create_sale


def _validate_owner(user_id: uuid.UUID | None, session_id: str | None) -> str | None:
    if user_id is None and (not session_id or not session_id.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either user_id or X-Session-Id is required",
        )
    return session_id.strip() if session_id else None


async def _get_or_create_active_cart(session: AsyncSession, user_id: uuid.UUID | None = None, session_id: str | None = None, channel: SaleChannel = SaleChannel.ECOMMERCE) -> Cart:
    cleaned_session = _validate_owner(user_id, session_id)
    stmt = (
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.product))
        .where(Cart.status == CartStatus.ACTIVE)
    )
    if user_id is not None:
        stmt = stmt.where(Cart.user_id == user_id)
    else:
        stmt = stmt.where(Cart.session_id == cleaned_session)

    cart = (await session.execute(stmt)).scalar_one_or_none()
    if cart is None:
        cart = Cart(
            user_id=user_id,
            session_id=None if user_id is not None else cleaned_session,
            channel=channel,
            status=CartStatus.ACTIVE,
            items=[],
        )
        session.add(cart)
        await session.flush()
    return cart


async def _get_active_cart_or_404(session: AsyncSession, user_id: uuid.UUID | None = None, session_id: str | None = None) -> Cart:
    cleaned_session = _validate_owner(user_id, session_id)
    stmt = (
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.product))
        .where(Cart.status == CartStatus.ACTIVE)
    )
    if user_id is not None:
        stmt = stmt.where(Cart.user_id == user_id)
    else:
        stmt = stmt.where(Cart.session_id == cleaned_session)

    cart = (await session.execute(stmt)).scalar_one_or_none()
    if cart is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Active cart not found"
        )
    return cart


async def add_item_to_cart(session: AsyncSession, data: CartItemAdd, user_id: uuid.UUID | None = None, session_id: str | None = None, channel: SaleChannel = SaleChannel.ECOMMERCE, cache: CacheBackend | None = None) -> CustomResponse:
    """Add a product to the active cart or increment its quantity after stock validation."""
    product = (
        await session.execute(select(Product).where(Product.id == data.product_id))
    ).scalar_one_or_none()
    if product is None or not product.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found or inactive",
        )

    cart = await _get_or_create_active_cart(session, user_id=user_id, session_id=session_id, channel=channel)
    existing_item = next((i for i in cart.items if i.product_id == data.product_id), None)
    new_qty = (existing_item.quantity if existing_item else 0) + data.quantity

    if product.quantity < new_qty:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient stock for '{product.name}' (available: {product.quantity})",
        )

    if existing_item is not None:
        existing_item.quantity = new_qty
        existing_item.updated_at = datetime.now(timezone.utc)
    else:
        cart.items.append(CartItem(cart_id=cart.id, product_id=product.id, quantity=new_qty, product=product))

    cart.updated_at = datetime.now(timezone.utc)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_cart_cache(cache, user_id=cart.user_id, session_id=cart.session_id)
    reloaded = await _get_active_cart_or_404(session, user_id=cart.user_id, session_id=cart.session_id)
    return CustomResponse(
        message="Item added to cart",
        data=build_cart_read(reloaded),
        status_code=status.HTTP_200_OK,
    )


async def update_cart_item(session: AsyncSession, product_id: uuid.UUID, data: CartItemUpdate, user_id: uuid.UUID | None = None, session_id: str | None = None, cache: CacheBackend | None = None) -> CustomResponse:
    """Set a cart item's quantity (or remove it when quantity == 0)."""
    cart = await _get_active_cart_or_404(session, user_id=user_id, session_id=session_id)
    item = next((i for i in cart.items if i.product_id == product_id), None)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found in cart"
        )

    if data.quantity == 0:
        cart.items.remove(item)
    else:
        if item.product.quantity < data.quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for '{item.product.name}' (available: {item.product.quantity})",
            )
        item.quantity = data.quantity
        item.updated_at = datetime.now(timezone.utc)

    cart.updated_at = datetime.now(timezone.utc)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_cart_cache(cache, user_id=cart.user_id, session_id=cart.session_id)
    reloaded = await _get_active_cart_or_404(session, user_id=cart.user_id, session_id=cart.session_id)
    return CustomResponse(
        message="Cart updated successfully",
        data=build_cart_read(reloaded),
        status_code=status.HTTP_200_OK,
    )


async def remove_cart_item(session: AsyncSession, product_id: uuid.UUID, user_id: uuid.UUID | None = None, session_id: str | None = None, cache: CacheBackend | None = None) -> CustomResponse:
    """Remove a single product from the active cart."""
    return await update_cart_item(
        session,
        product_id,
        CartItemUpdate(quantity=0),
        user_id=user_id,
        session_id=session_id,
        cache=cache,
    )


async def clear_cart(session: AsyncSession, user_id: uuid.UUID | None = None, session_id: str | None = None, cache: CacheBackend | None = None) -> CustomResponse:
    """Remove all items from the active cart."""
    cart = await _get_active_cart_or_404(session, user_id=user_id, session_id=session_id)
    cart.items.clear()
    cart.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_cart_cache(cache, user_id=cart.user_id, session_id=cart.session_id)
    return CustomResponse(
        message="Cart cleared successfully",
        status_code=status.HTTP_200_OK,
    )


async def merge_guest_cart(session: AsyncSession, user_id: uuid.UUID, session_id: str, cache: CacheBackend | None = None) -> CustomResponse:
    """Merge a guest session cart into a logged-in user's active cart."""
    try:
        guest_cart = await _get_active_cart_or_404(session, session_id=session_id)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise

        # Login can trigger a merge even when the visitor never had a guest cart.
        # Create (or reuse) the user's empty cart so the follow-up GET succeeds.
        await _get_or_create_active_cart(session, user_id=user_id)
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        await invalidate_cart_cache(cache, user_id=user_id, session_id=session_id)
        reloaded = await _get_active_cart_or_404(session, user_id=user_id)
        return CustomResponse(
            message="Guest cart merged successfully",
            data=build_cart_read(reloaded),
            status_code=status.HTTP_200_OK,
        )

    user_cart = await _get_or_create_active_cart(session, user_id=user_id, channel=guest_cart.channel)

    existing_by_pid = {item.product_id: item for item in user_cart.items}
    for guest_item in list(guest_cart.items):
        target = existing_by_pid.get(guest_item.product_id)
        desired_qty = (target.quantity if target else 0) + guest_item.quantity
        capped_qty = min(desired_qty, guest_item.product.quantity)
        if capped_qty <= 0:
            continue
        if target is not None:
            target.quantity = capped_qty
            target.updated_at = datetime.now(timezone.utc)
        else:
            user_cart.items.append(
                CartItem(
                    cart_id=user_cart.id,
                    product_id=guest_item.product_id,
                    quantity=capped_qty,
                    product=guest_item.product,
                )
            )

    guest_cart.status = CartStatus.CONVERTED
    guest_cart.updated_at = datetime.now(timezone.utc)
    user_cart.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_cart_cache(cache, user_id=user_id, session_id=session_id)
    reloaded = await _get_active_cart_or_404(session, user_id=user_id)
    return CustomResponse(
        message="Guest cart merged successfully",
        data=build_cart_read(reloaded),
        status_code=status.HTTP_200_OK,
    )


async def checkout_cart(session: AsyncSession, data: CartCheckoutRequest, user_id: uuid.UUID | None = None, session_id: str | None = None, cache: CacheBackend | None = None) -> CustomResponse:
    """Convert the active cart into a Sale via sales/services.py and mark the cart converted."""
    cart = await _get_active_cart_or_404(session, user_id=user_id, session_id=session_id)
    if not cart.items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot checkout an empty cart"
        )

    sale_payload = SaleCreate(
        channel=cart.channel,
        customer_id=cart.user_id,
        cashier_id=data.cashier_id,
        discount_code=data.discount_code or cart.discount_code,
        discount_amount=data.discount_amount,
        tax_amount=data.tax_amount,
        payment_method=data.payment_method,
        amount_paid=data.amount_paid,
        notes=data.notes,
        tag_ids=data.tag_ids,
        delivery=data.delivery,
        items=[SaleItemCreate(product_id=i.product_id, quantity=i.quantity) for i in cart.items],
    )

    cart.status = CartStatus.CONVERTED
    cart.updated_at = datetime.now(timezone.utc)
    # create_sale commits the sale, stock deductions, inventory transactions, and cart status atomically.
    sale_response = await create_sale(session, sale_payload, cache=cache)
    await invalidate_cart_cache(cache, user_id=cart.user_id, session_id=cart.session_id)
    return sale_response
