import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.response import CustomResponse, DataResponse, MessageResponse
from dbconfig.db import get_session
from services.schema import ServiceCreate, ServiceRead, ServiceUpdate
from services.selectors import get_service_by_id, list_services
from services.services import create_service, delete_service, update_service
from tenancy.dependencies import require_tenant_context

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/services",
    tags=["services"],
    dependencies=[Depends(require_tenant_context)],
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[ServiceRead],
)
async def create_service_route(
    data: ServiceCreate, session: SessionDep, cache: CacheDep
) -> CustomResponse:
    return await create_service(session, data, cache)


@router.get(
    "",
    response_model=DataResponse[PaginatedResponse[ServiceRead]],
)
async def list_services_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    search: str | None = Query(default=None, description="Search by name or description"),
    category_id: uuid.UUID | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    min_price: Decimal | None = Query(default=None, ge=0),
    max_price: Decimal | None = Query(default=None, ge=0),
) -> CustomResponse:
    return await list_services(
        session,
        pagination,
        cache=cache,
        search=search,
        category_id=category_id,
        is_active=is_active,
        min_price=min_price,
        max_price=max_price,
    )


@router.get("/{service_id}", response_model=DataResponse[ServiceRead])
async def get_service_route(
    service_id: uuid.UUID, session: SessionDep, cache: CacheDep
) -> CustomResponse:
    return await get_service_by_id(session, service_id, cache)


@router.patch("/{service_id}", response_model=DataResponse[ServiceRead])
async def update_service_route(
    service_id: uuid.UUID,
    data: ServiceUpdate,
    session: SessionDep,
    cache: CacheDep,
) -> CustomResponse:
    return await update_service(session, service_id, data, cache)


@router.delete("/{service_id}", response_model=MessageResponse)
async def delete_service_route(
    service_id: uuid.UUID, session: SessionDep, cache: CacheDep
) -> CustomResponse:
    return await delete_service(session, service_id, cache)
