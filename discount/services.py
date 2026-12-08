import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from discount.models import Discount, DiscountScope, DiscountType
from discount.schema import (
    DiscountCreate,
    DiscountRead,
    DiscountUpdate,
    DiscountValidateRequest,
    DiscountValidationResult,
)
from discount.selectors import invalidate_discount_cache
from inventory.models import Category, Product


async def _get_discount_or_404(session: AsyncSession, discount_id: uuid.UUID) -> Discount:
    stmt = (
        select(Discount)
        .options(selectinload(Discount.products), selectinload(Discount.categories))
        .where(Discount.id == discount_id)
    )
    discount = (await session.execute(stmt)).scalar_one_or_none()
    if discount is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Discount not found"
        )
    return discount


async def _resolve_products(session: AsyncSession, product_ids: list[uuid.UUID]) -> list[Product]:
    if not product_ids:
        return []
    products = list(
        (await session.execute(select(Product).where(Product.id.in_(product_ids))))
        .scalars()
        .all()
    )
    if len(products) != len(set(product_ids)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more products were not found",
        )
    return products


async def _resolve_categories(session: AsyncSession, category_ids: list[uuid.UUID]) -> list[Category]:
    if not category_ids:
        return []
    categories = list(
        (await session.execute(select(Category).where(Category.id.in_(category_ids))))
        .scalars()
        .all()
    )
    if len(categories) != len(set(category_ids)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more categories were not found",
        )
    return categories


async def create_discount(session: AsyncSession, data: DiscountCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Create a discount rule or promo code and invalidate caches."""
    if data.code:
        existing = (
            await session.execute(select(Discount.id).where(Discount.code == data.code))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A discount with this code already exists",
            )

    products = await _resolve_products(session, data.product_ids)
    categories = await _resolve_categories(session, data.category_ids)

    payload = data.model_dump(exclude={"product_ids", "category_ids"})
    discount = Discount(**payload, products=products, categories=categories)

    try:
        session.add(discount)
        await session.commit()
        await session.refresh(discount)
    except Exception:
        await session.rollback()
        raise

    await invalidate_discount_cache(cache, code=discount.code)
    return CustomResponse(
        message="Discount created successfully",
        data=DiscountRead.model_validate(discount),
        status_code=status.HTTP_201_CREATED,
    )


async def update_discount(session: AsyncSession, discount_id: uuid.UUID, data: DiscountUpdate, cache: CacheBackend | None = None) -> CustomResponse:
    """Partially update a discount rule and invalidate old + new cache keys."""
    discount = await _get_discount_or_404(session, discount_id)
    old_code = discount.code
    updates = data.model_dump(exclude_unset=True)

    if "code" in updates and updates["code"] is not None:
        updates["code"] = updates["code"].strip().upper() or None
        if updates["code"] and updates["code"] != discount.code:
            existing = (
                await session.execute(
                    select(Discount.id).where(Discount.code == updates["code"])
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A discount with this code already exists",
                )

    product_ids = updates.pop("product_ids", None)
    category_ids = updates.pop("category_ids", None)
    if product_ids is not None:
        discount.products = await _resolve_products(session, product_ids)
    if category_ids is not None:
        discount.categories = await _resolve_categories(session, category_ids)

    for field, value in updates.items():
        setattr(discount, field, value)
    discount.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
        await session.refresh(discount)
    except Exception:
        await session.rollback()
        raise

    await invalidate_discount_cache(cache, discount.id, code=old_code)
    if discount.code and discount.code != old_code:
        await invalidate_discount_cache(cache, code=discount.code)

    return CustomResponse(
        message="Discount updated successfully",
        data=DiscountRead.model_validate(discount),
        status_code=status.HTTP_200_OK,
    )


async def delete_discount(session: AsyncSession, discount_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Delete a discount rule and invalidate its caches."""
    discount = await _get_discount_or_404(session, discount_id)
    old_code = discount.code

    try:
        await session.delete(discount)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_discount_cache(cache, discount_id, code=old_code)
    return CustomResponse(
        message="Discount deleted successfully",
        status_code=status.HTTP_200_OK,
    )


def _ensure_aware_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def compute_discount(session: AsyncSession, data: DiscountValidateRequest) -> tuple[Discount, Decimal]:
    """Validate a promo code against order/item rules and return (Discount, discount_amount)."""
    cleaned_code = data.code.strip().upper()
    stmt = (
        select(Discount)
        .options(selectinload(Discount.products), selectinload(Discount.categories))
        .where(Discount.code == cleaned_code)
    )
    discount = (await session.execute(stmt)).scalar_one_or_none()
    if discount is None or not discount.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Discount code is invalid or inactive",
        )

    now = datetime.now(timezone.utc)
    if discount.starts_at and now < _ensure_aware_utc(discount.starts_at):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Discount code is not active yet",
        )
    if discount.ends_at and now > _ensure_aware_utc(discount.ends_at):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Discount code has expired",
        )
    if discount.channel is not None and discount.channel != data.channel:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Discount code is only valid for {discount.channel.value} sales",
        )
    if discount.usage_limit is not None and discount.usage_count >= discount.usage_limit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Discount code usage limit reached",
        )
    if data.subtotal < discount.min_order_amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum order amount is {discount.min_order_amount}",
        )

    applicable_amount = data.subtotal
    if discount.scope == DiscountScope.PRODUCT:
        allowed_ids = {p.id for p in discount.products}
        applicable_amount = sum(
            (item.line_total for item in data.items if item.product_id in allowed_ids),
            Decimal("0.00"),
        )
    elif discount.scope == DiscountScope.CATEGORY:
        allowed_cat_ids = {c.id for c in discount.categories}
        applicable_amount = sum(
            (
                item.line_total
                for item in data.items
                if item.category_id is not None and item.category_id in allowed_cat_ids
            ),
            Decimal("0.00"),
        )

    if applicable_amount <= Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No items in this order qualify for the discount code",
        )

    if discount.discount_type == DiscountType.PERCENTAGE:
        raw_discount = (applicable_amount * discount.value / Decimal("100.00")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    else:
        raw_discount = discount.value

    if discount.max_discount_amount is not None:
        raw_discount = min(raw_discount, discount.max_discount_amount)

    return discount, min(raw_discount, applicable_amount)


async def validate_discount(session: AsyncSession, data: DiscountValidateRequest) -> CustomResponse:
    """Validate a promo code against order/item rules and compute the discount amount."""
    discount, final_discount = await compute_discount(session, data)
    result = DiscountValidationResult(
        discount_id=discount.id,
        code=discount.code,
        name=discount.name,
        discount_type=discount.discount_type,
        discount_amount=final_discount,
    )
    return CustomResponse(
        message="Discount validated successfully",
        data=result,
        status_code=status.HTTP_200_OK,
    )
