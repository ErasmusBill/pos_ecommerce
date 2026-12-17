import uuid
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from cart.models import Cart, CartItem, CartStatus
from cart.schema import CartItemRead, CartRead
from common.cache import CacheBackend
from common.response import CustomResponse

CART_CACHE_TTL_SECONDS = 300


def cart_cache_key(user_id: uuid.UUID | None = None, session_id: str | None = None) -> str:
    if user_id is not None:
        return f"cart:active:user:{user_id}"
    if session_id:
        return f"cart:active:session:{session_id.strip()}"
    raise ValueError("Either user_id or session_id must be provided")


async def invalidate_cart_cache(cache: CacheBackend | None, user_id: uuid.UUID | None = None, session_id: str | None = None) -> None:
    """Invalidate active cart cache for a user or guest session."""
    if cache is None:
        return
    keys = [
        k
        for k in (
            cart_cache_key(user_id=user_id) if user_id is not None else None,
            cart_cache_key(session_id=session_id) if session_id else None,
        )
        if k is not None
    ]
    if keys:
        await cache.delete(*keys)


def _cart_base_query() -> Select[tuple[Cart]]:
    """Select Cart with items and their live Product details eagerly loaded."""
    return select(Cart).options(
        selectinload(Cart.items).selectinload(CartItem.product)
    )


def build_cart_read(cart: Cart) -> CartRead:
    """Build CartRead with live product prices, images, and computed subtotal."""
    items_read: list[CartItemRead] = []
    subtotal = Decimal("0.00")
    item_count = 0

    for item in cart.items:
        product = item.product
        line_total = product.selling_price * item.quantity
        subtotal += line_total
        item_count += item.quantity
        items_read.append(
            CartItemRead(
                id=item.id,
                product_id=product.id,
                sku=product.sku,
                name=product.name,
                unit_price=product.selling_price,
                quantity=item.quantity,
                line_total=line_total,
                image_url=product.image_url,
                thumbnail=product.thumbnail,
                blurhash=product.blurhash,
            )
        )

    return CartRead(
        id=cart.id,
        user_id=cart.user_id,
        session_id=cart.session_id,
        channel=cart.channel,
        status=cart.status,
        discount_code=cart.discount_code,
        item_count=item_count,
        subtotal=subtotal,
        created_at=cart.created_at,
        updated_at=cart.updated_at,
        items=items_read,
    )


async def get_active_cart(session: AsyncSession, user_id: uuid.UUID | None = None, session_id: str | None = None, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch the active cart for a user or guest session using cache-aside."""
    if user_id is None and not session_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either user_id or session_id is required",
        )

    key = cart_cache_key(user_id=user_id, session_id=session_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Cart retrieved successfully",
                data=CartRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = _cart_base_query().where(Cart.status == CartStatus.ACTIVE)
    if user_id is not None:
        stmt = stmt.where(Cart.user_id == user_id)
    else:
        stmt = stmt.where(Cart.session_id == session_id.strip())

    cart = (await session.execute(stmt)).scalar_one_or_none()
    if cart is None:
        # A customer with no previous cart should still receive an empty cart.
        cart = Cart(
            user_id=user_id,
            session_id=None if user_id is not None else session_id.strip(),
            status=CartStatus.ACTIVE,
        )
        session.add(cart)
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        await session.refresh(cart)

    cart = (await session.execute(
        _cart_base_query().where(Cart.id == cart.id)
    )).scalar_one()

    cart_read = build_cart_read(cart)
    if cache is not None:
        await cache.set(key, cart_read.model_dump_json(), ex=CART_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Cart retrieved successfully",
        data=cart_read,
        status_code=status.HTTP_200_OK,
    )
