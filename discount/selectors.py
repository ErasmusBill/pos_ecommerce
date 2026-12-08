import uuid

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheBackend
from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from discount.models import Discount, DiscountUsage
from discount.schema import DiscountRead, DiscountUsageRead
from sales.models import SaleChannel

DISCOUNT_CACHE_TTL_SECONDS = 300
DISCOUNTS_LIST_CACHE_TTL_SECONDS = 60
DISCOUNTS_LIST_VERSION_KEY = "discount:list:version"


def discount_cache_key(discount_id: uuid.UUID) -> str:
    return f"discount:{discount_id}"


def discount_code_cache_key(code: str) -> str:
    return f"discount:code:{code.strip().upper()}"


async def invalidate_discount_cache(cache: CacheBackend | None, discount_id: uuid.UUID | None = None, code: str | None = None) -> None:
    """Invalidate single-discount, promo-code, and list caches after a commit."""
    if cache is None:
        return
    keys = [k for k in (
        discount_cache_key(discount_id) if discount_id is not None else None,
        discount_code_cache_key(code) if code else None,
    ) if k is not None]
    if keys:
        await cache.delete(*keys)
    await cache.incr(DISCOUNTS_LIST_VERSION_KEY)


async def get_discount_by_id(session: AsyncSession, discount_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch a single discount by ID using cache-aside."""
    key = discount_cache_key(discount_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Discount retrieved successfully",
                data=DiscountRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    discount = (
        await session.execute(select(Discount).where(Discount.id == discount_id))
    ).scalar_one_or_none()
    if discount is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Discount not found"
        )

    read = DiscountRead.model_validate(discount)
    if cache is not None:
        await cache.set(key, read.model_dump_json(), ex=DISCOUNT_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Discount retrieved successfully",
        data=read,
        status_code=status.HTTP_200_OK,
    )


async def get_discount_by_code(session: AsyncSession, code: str, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch a single discount by promo code using cache-aside."""
    cleaned = code.strip().upper()
    key = discount_code_cache_key(cleaned)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Discount retrieved successfully",
                data=DiscountRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    discount = (
        await session.execute(select(Discount).where(Discount.code == cleaned))
    ).scalar_one_or_none()
    if discount is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Discount code not found"
        )

    read = DiscountRead.model_validate(discount)
    if cache is not None:
        await cache.set(key, read.model_dump_json(), ex=DISCOUNT_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Discount retrieved successfully",
        data=read,
        status_code=status.HTTP_200_OK,
    )


async def list_discounts(session: AsyncSession, params: PaginationParams, cache: CacheBackend | None = None, is_active: bool | None = None, channel: SaleChannel | None = None, search: str | None = None) -> CustomResponse:
    """Return paginated discounts with filters and versioned caching."""
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(DISCOUNTS_LIST_VERSION_KEY)) or "0"
        q = (search or "").strip().lower()
        ch = channel.value if channel is not None else "all"
        list_key = f"discount:list:v{version}:p={params.page}:s={params.page_size}:active={is_active}:ch={ch}:q={q}"
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Discounts retrieved successfully",
                data=PaginatedResponse[DiscountRead].model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = select(Discount).order_by(Discount.created_at.desc())
    if is_active is not None:
        stmt = stmt.where(Discount.is_active == is_active)
    if channel is not None:
        stmt = stmt.where(or_(Discount.channel == channel, Discount.channel.is_(None)))
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(or_(Discount.name.ilike(pattern), Discount.code.ilike(pattern)))

    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[DiscountRead](
        items=[DiscountRead.model_validate(d) for d in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(list_key, response_data.model_dump_json(), ex=DISCOUNTS_LIST_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Discounts retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def list_discount_usages(session: AsyncSession, discount_id: uuid.UUID, params: PaginationParams) -> CustomResponse:
    """Return paginated usage audit records for a discount."""
    stmt = (
        select(DiscountUsage)
        .where(DiscountUsage.discount_id == discount_id)
        .order_by(DiscountUsage.used_at.desc())
    )
    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[DiscountUsageRead](
        items=[DiscountUsageRead.model_validate(u) for u in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )
    return CustomResponse(
        message="Discount usages retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )
