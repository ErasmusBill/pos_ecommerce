import secrets
import string
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.images import delete_saved_image, process_image, save_processed_image
from common.response import CustomResponse
from inventory.models import (
    AuditStock,
    Category,
    InventoryTransaction,
    Product,
    TransactionType,
)
from inventory.schema import (
    AuditStockCreate,
    AuditStockRead,
    CategoryCreate,
    CategoryRead,
    CategoryUpdate,
    InventoryTransactionCreate,
    InventoryTransactionRead,
    InventoryReceiveCreate,
    InventoryReceiveRead,
    ProductCreate,
    ProductRead,
    ProductUpdate,
)
from inventory.selectors import (
    invalidate_category_cache,
    invalidate_product_cache,
)
from services.models import Service


async def _get_category_or_404(session: AsyncSession, category_id: uuid.UUID) -> Category:
    category = (
        await session.execute(select(Category).where(Category.id == category_id))
    ).scalar_one_or_none()
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
        )
    return category


async def _get_product_or_404(session: AsyncSession, product_id: uuid.UUID) -> Product:
    stmt = (
        select(Product)
        .options(selectinload(Product.category))
        .where(Product.id == product_id)
    )
    product = (await session.execute(stmt)).scalar_one_or_none()
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )
    return product


def _generate_product_sku() -> str:
    alphabet = string.ascii_uppercase + string.digits
    suffix = "".join(secrets.choice(alphabet) for _ in range(12))
    return f"SKU-{suffix}"


async def create_category(session: AsyncSession, data: CategoryCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Create a product category and invalidate category/product list caches."""
    existing = (
        await session.execute(select(Category).where(Category.name == data.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A category with this name already exists",
        )

    category = Category(**data.model_dump())
    try:
        session.add(category)
        await session.commit()
        await session.refresh(category)
    except Exception:
        await session.rollback()
        raise

    await invalidate_category_cache(cache)
    return CustomResponse(
        message="Category created successfully",
        data=CategoryRead.model_validate(category),
        status_code=status.HTTP_201_CREATED,
    )


async def update_category(session: AsyncSession, category_id: uuid.UUID, data: CategoryUpdate, cache: CacheBackend | None = None) -> CustomResponse:
    """Partially update a category and invalidate caches."""
    category = await _get_category_or_404(session, category_id)
    updates = data.model_dump(exclude_unset=True)

    if "name" in updates and updates["name"] != category.name:
        existing = (
            await session.execute(
                select(Category).where(Category.name == updates["name"])
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A category with this name already exists",
            )

    for field, value in updates.items():
        setattr(category, field, value)
    category.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
        await session.refresh(category)
    except Exception:
        await session.rollback()
        raise

    await invalidate_category_cache(cache, category_id)
    return CustomResponse(
        message="Category updated successfully",
        data=CategoryRead.model_validate(category),
        status_code=status.HTTP_200_OK,
    )


async def upload_category_image(session: AsyncSession, category_id: uuid.UUID, file: UploadFile, cache: CacheBackend | None = None) -> CustomResponse:
    """Compress, thumbnail, BlurHash, and save a category image."""
    category = await _get_category_or_404(session, category_id)
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty"
        )

    processed = process_image(raw_bytes)
    image_url, thumbnail_url = save_processed_image(processed, subdir="categories")
    old_image, old_thumb = category.image_url, category.thumbnail

    category.image_url = image_url
    category.thumbnail = thumbnail_url
    category.blurhash = processed.blurhash
    category.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        delete_saved_image(image_url)
        delete_saved_image(thumbnail_url)
        raise

    delete_saved_image(old_image)
    delete_saved_image(old_thumb)
    await invalidate_category_cache(cache, category.id)
    await session.refresh(category)
    return CustomResponse(
        message="Category image uploaded successfully",
        data=CategoryRead.model_validate(category),
        status_code=status.HTTP_200_OK,
    )


async def delete_category(session: AsyncSession, category_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Delete an empty category and invalidate caches."""
    category = await _get_category_or_404(session, category_id)
    has_products = (
        await session.execute(
            select(Product.id).where(Product.category_id == category_id).limit(1)
        )
    ).scalar_one_or_none()
    if has_products is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete category that still has products",
        )
    has_services = (
        await session.execute(
            select(Service.id).where(Service.category_id == category_id).limit(1)
        )
    ).scalar_one_or_none()
    if has_services is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete category that still has services",
        )

    try:
        await session.delete(category)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_category_cache(cache, category_id)
    return CustomResponse(
        message="Category deleted successfully",
        status_code=status.HTTP_200_OK,
    )


async def create_product(session: AsyncSession, data: ProductCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Create a product (and initial stock transaction if quantity > 0) atomically."""
    await _get_category_or_404(session, data.category_id)
    sku = data.sku.strip() if data.sku is not None else ""
    if not sku:
        sku = _generate_product_sku()

    code_filters = [Product.sku == sku]
    if data.barcode:
        code_filters.append(Product.barcode == data.barcode)
    existing = (
        await session.execute(select(Product).where(or_(*code_filters)))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU or barcode already exists",
        )

    product = Product(**data.model_dump(exclude={"sku"}), sku=sku)
    try:
        session.add(product)
        await session.flush()
        if data.quantity > 0:
            session.add(
                InventoryTransaction(
                    product_id=product.id,
                    quantity=data.quantity,
                    transaction_type=TransactionType.ADDITION,
                )
            )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_product_cache(cache, sku=product.sku, barcode=product.barcode)
    created = await _get_product_or_404(session, product.id)
    return CustomResponse(
        message="Product created successfully",
        data=ProductRead.model_validate(created),
        status_code=status.HTTP_201_CREATED,
    )


async def update_product(session: AsyncSession, product_id: uuid.UUID, data: ProductUpdate, cache: CacheBackend | None = None) -> CustomResponse:
    """Partially update a product and invalidate old + new cache keys."""
    product = await _get_product_or_404(session, product_id)
    old_sku, old_barcode = product.sku, product.barcode
    updates = data.model_dump(exclude_unset=True)

    if "category_id" in updates and updates["category_id"] != product.category_id:
        await _get_category_or_404(session, updates["category_id"])

    if "sku" in updates and updates["sku"] != product.sku:
        if (
            await session.execute(select(Product.id).where(Product.sku == updates["sku"]))
        ).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A product with this SKU already exists",
            )

    if "barcode" in updates and updates["barcode"] and updates["barcode"] != product.barcode:
        if (
            await session.execute(
                select(Product.id).where(Product.barcode == updates["barcode"])
            )
        ).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A product with this barcode already exists",
            )

    for field, value in updates.items():
        setattr(product, field, value)
    product.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_product_cache(cache, product_id, sku=old_sku, barcode=old_barcode)
    if product.sku != old_sku or product.barcode != old_barcode:
        await invalidate_product_cache(cache, sku=product.sku, barcode=product.barcode)

    updated = await _get_product_or_404(session, product_id)
    return CustomResponse(
        message="Product updated successfully",
        data=ProductRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def delete_product(session: AsyncSession, product_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Delete a product and invalidate its caches."""
    product = await _get_product_or_404(session, product_id)
    sku, barcode = product.sku, product.barcode
    old_image, old_thumb = product.image_url, product.thumbnail

    try:
        await session.delete(product)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    delete_saved_image(old_image)
    delete_saved_image(old_thumb)
    await invalidate_product_cache(cache, product_id, sku=sku, barcode=barcode)
    return CustomResponse(
        message="Product deleted successfully",
        status_code=status.HTTP_200_OK,
    )


async def record_inventory_transaction(session: AsyncSession, data: InventoryTransactionCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Atomically adjust product stock and append an immutable InventoryTransaction."""
    product = await _get_product_or_404(session, data.product_id)

    if data.transaction_type in (TransactionType.ADDITION, TransactionType.RETURN):
        product.quantity += data.quantity
    elif data.transaction_type in (TransactionType.REMOVAL, TransactionType.SALE):
        if product.quantity < data.quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Insufficient stock for this operation",
            )
        product.quantity -= data.quantity
    elif data.transaction_type == TransactionType.ADJUSTMENT:
        product.quantity = data.quantity

    product.updated_at = datetime.now(timezone.utc)
    tx = InventoryTransaction(
        product_id=product.id,
        quantity=data.quantity,
        transaction_type=data.transaction_type,
    )

    try:
        session.add(tx)
        await session.commit()
        await session.refresh(tx)
    except Exception:
        await session.rollback()
        raise

    await invalidate_product_cache(cache, product.id, sku=product.sku, barcode=product.barcode)
    return CustomResponse(
        message="Inventory transaction recorded successfully",
        data=InventoryTransactionRead.model_validate(tx),
        status_code=status.HTTP_201_CREATED,
    )


async def receive_inventory_by_code(
    session: AsyncSession,
    data: InventoryReceiveCreate,
    cache: CacheBackend | None = None,
) -> CustomResponse:
    """Receive a box/case by scanning its SKU/barcode once and entering unit count."""
    code = data.code.strip()
    matches = list((await session.execute(
        select(Product)
        .options(selectinload(Product.category))
        .where(or_(Product.barcode == code, Product.sku == code))
        .limit(2)
    )).scalars().all())
    if not matches:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    if len(matches) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Product code matches multiple products",
        )
    product = matches[0]

    product.quantity += data.quantity
    product.updated_at = datetime.now(timezone.utc)
    transaction = InventoryTransaction(
        product_id=product.id,
        quantity=data.quantity,
        transaction_type=TransactionType.ADDITION,
    )
    try:
        session.add(transaction)
        await session.commit()
        await session.refresh(transaction)
    except Exception:
        await session.rollback()
        raise

    await invalidate_product_cache(
        cache, product.id, sku=product.sku, barcode=product.barcode
    )
    return CustomResponse(
        message="Stock received successfully",
        data=InventoryReceiveRead(
            product=ProductRead.model_validate(product),
            transaction=InventoryTransactionRead.model_validate(transaction),
        ),
        status_code=status.HTTP_201_CREATED,
    )


async def record_stock_audit(session: AsyncSession, data: AuditStockCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Record a physical stocktake audit and reconcile product quantity if needed."""
    product = await _get_product_or_404(session, data.product_id)
    audit_kwargs = {"product_id": product.id, "audited_quantity": data.audited_quantity}
    if data.audit_date is not None:
        audit_kwargs["audit_date"] = data.audit_date

    audit = AuditStock(**audit_kwargs)
    try:
        session.add(audit)
        if product.quantity != data.audited_quantity:
            product.quantity = data.audited_quantity
            product.updated_at = datetime.now(timezone.utc)
            session.add(
                InventoryTransaction(
                    product_id=product.id,
                    quantity=data.audited_quantity,
                    transaction_type=TransactionType.ADJUSTMENT,
                )
            )
        await session.commit()
        await session.refresh(audit)
    except Exception:
        await session.rollback()
        raise

    await invalidate_product_cache(cache, product.id, sku=product.sku, barcode=product.barcode)
    return CustomResponse(
        message="Stock audit recorded successfully",
        data=AuditStockRead.model_validate(audit),
        status_code=status.HTTP_201_CREATED,
    )


async def upload_product_image(session: AsyncSession, product_id: uuid.UUID, file: UploadFile, cache: CacheBackend | None = None) -> CustomResponse:
    """Compress, thumbnail, BlurHash, and save a product image."""
    product = await _get_product_or_404(session, product_id)
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty"
        )

    processed = process_image(raw_bytes)
    image_url, thumbnail_url = save_processed_image(processed, subdir="products")
    old_image, old_thumb = product.image_url, product.thumbnail

    product.image_url = image_url
    product.thumbnail = thumbnail_url
    product.blurhash = processed.blurhash
    product.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        delete_saved_image(image_url)
        delete_saved_image(thumbnail_url)
        raise

    delete_saved_image(old_image)
    delete_saved_image(old_thumb)
    await invalidate_product_cache(cache, product.id, sku=product.sku, barcode=product.barcode)
    updated = await _get_product_or_404(session, product.id)
    return CustomResponse(
        message="Product image uploaded successfully",
        data=ProductRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )
