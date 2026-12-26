import uuid
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import Select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from services.models import Service
from services.schema import ServiceRead

SERVICE_CACHE_TTL_SECONDS = 300
SERVICES_LIST_CACHE_TTL_SECONDS = 60
SERVICES_LIST_VERSION_KEY = "services:list:version"


def service_cache_key(service_id: uuid.UUID) -> str:
    return f"services:service:{service_id}"


async def invalidate_service_cache(
    cache: CacheBackend | None, service_id: uuid.UUID | None = None
) -> None:
    """Invalidate single-service and service list caches after a commit."""
    if cache is None:
        return
    if service_id is not None:
        await cache.delete(service_cache_key(service_id))
    await cache.incr(SERVICES_LIST_VERSION_KEY)


def _service_base_query() -> Select[tuple[Service]]:
    return select(Service).options(selectinload(Service.category))


async def get_service_by_id(
    session: AsyncSession, service_id: uuid.UUID, cache: CacheBackend | None = None
) -> CustomResponse:
    """Fetch a single service by ID using cache-aside."""
    key = service_cache_key(service_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Service retrieved successfully",
                data=ServiceRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    service = (
        await session.execute(_service_base_query().where(Service.id == service_id))
    ).scalar_one_or_none()
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Service not found"
        )

    service_read = ServiceRead.model_validate(service)
    if cache is not None:
        await cache.set(key, service_read.model_dump_json(), ex=SERVICE_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Service retrieved successfully",
        data=service_read,
        status_code=status.HTTP_200_OK,
    )


async def list_services(
    session: AsyncSession,
    params: PaginationParams,
    cache: CacheBackend | None = None,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
) -> CustomResponse:
    """Return paginated services with filters and versioned caching."""
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(SERVICES_LIST_VERSION_KEY)) or "0"
        q = (search or "").strip().lower()
        list_key = (
            f"services:list:v{version}:p={params.page}:s={params.page_size}"
            f":q={q}:cat={category_id}:active={is_active}:min={min_price}:max={max_price}"
        )
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Services retrieved successfully",
                data=PaginatedResponse[ServiceRead].model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = _service_base_query().order_by(Service.created_at.desc())
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(Service.name.ilike(pattern), Service.description.ilike(pattern))
        )
    if category_id is not None:
        stmt = stmt.where(Service.category_id == category_id)
    if is_active is not None:
        stmt = stmt.where(Service.is_active == is_active)
    if min_price is not None:
        stmt = stmt.where(Service.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(Service.price <= max_price)

    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[ServiceRead](
        items=[ServiceRead.model_validate(s) for s in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(
            list_key, response_data.model_dump_json(), ex=SERVICES_LIST_CACHE_TTL_SECONDS
        )

    return CustomResponse(
        message="Services retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )
