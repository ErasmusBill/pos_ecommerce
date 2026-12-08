import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from cart.schema import CartCheckoutRequest, CartItemAdd, CartItemUpdate
from cart.selectors import get_active_cart
from cart.services import (
    add_item_to_cart,
    checkout_cart,
    clear_cart,
    merge_guest_cart,
    remove_cart_item,
    update_cart_item,
)
from common.cache import CacheDep
from common.rate_limit import rate_limit
from common.response import CustomResponse
from dbconfig.db import get_session
from sales.models import SaleChannel

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(prefix="/cart", tags=["cart"])


@router.get("")
async def get_cart_route(
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID | None = Query(default=None),
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> CustomResponse:
    return await get_active_cart(session, user_id=user_id, session_id=x_session_id, cache=cache)


@router.post("/items")
async def add_cart_item_route(
    data: CartItemAdd,
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID | None = Query(default=None),
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
    channel: SaleChannel = Query(default=SaleChannel.ECOMMERCE),
) -> CustomResponse:
    return await add_item_to_cart(
        session, data, user_id=user_id, session_id=x_session_id, channel=channel, cache=cache
    )


@router.patch("/items/{product_id}")
async def update_cart_item_route(
    product_id: uuid.UUID,
    data: CartItemUpdate,
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID | None = Query(default=None),
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> CustomResponse:
    return await update_cart_item(
        session, product_id, data, user_id=user_id, session_id=x_session_id, cache=cache
    )


@router.delete("/items/{product_id}")
async def remove_cart_item_route(
    product_id: uuid.UUID,
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID | None = Query(default=None),
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> CustomResponse:
    return await remove_cart_item(
        session, product_id, user_id=user_id, session_id=x_session_id, cache=cache
    )


@router.delete("")
async def clear_cart_route(
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID | None = Query(default=None),
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> CustomResponse:
    return await clear_cart(session, user_id=user_id, session_id=x_session_id, cache=cache)


@router.post("/merge")
async def merge_guest_cart_route(
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID = Query(...),
    x_session_id: str = Header(..., alias="X-Session-Id"),
) -> CustomResponse:
    return await merge_guest_cart(session, user_id=user_id, session_id=x_session_id, cache=cache)


@router.post("/checkout", dependencies=[Depends(rate_limit())])
async def checkout_cart_route(
    data: CartCheckoutRequest,
    session: SessionDep,
    cache: CacheDep,
    user_id: uuid.UUID | None = Query(default=None),
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> CustomResponse:
    return await checkout_cart(session, data, user_id=user_id, session_id=x_session_id, cache=cache)
