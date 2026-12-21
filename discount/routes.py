import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.rate_limit import rate_limit
from common.pagination import PaginatedResponse, PaginationDep
from common.response import CustomResponse, DataResponse, MessageResponse
from dbconfig.db import get_session
from tenancy.dependencies import require_tenant_context
from discount.schema import (
    DiscountCreate,
    DiscountRead,
    DiscountUpdate,
    DiscountValidateRequest,
    DiscountValidationResult,
    DiscountUsageRead,
)
from discount.selectors import (
    get_discount_by_code,
    get_discount_by_id,
    list_discount_usages,
    list_discounts,
)
from discount.services import (
    create_discount,
    delete_discount,
    update_discount,
    validate_discount,
)
from sales.models import SaleChannel

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/discount",
    tags=["discount"],
    dependencies=[Depends(require_tenant_context)],
)


@router.post(
    "/validate",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
    response_model=DataResponse[DiscountValidationResult],
)
async def validate_discount_route(data: DiscountValidateRequest, session: SessionDep) -> CustomResponse:
    return await validate_discount(session, data)


@router.get("/code/{code}", response_model=DataResponse[DiscountRead])
async def get_discount_by_code_route(code: str, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await get_discount_by_code(session, code, cache)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[DiscountRead],
)
async def create_discount_route(data: DiscountCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_discount(session, data, cache)


@router.get(
    "",
    response_model=DataResponse[PaginatedResponse[DiscountRead]],
)
async def list_discounts_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    is_active: bool | None = Query(default=None),
    channel: SaleChannel | None = Query(default=None),
    search: str | None = Query(default=None, description="Search by name or code"),
) -> CustomResponse:
    return await list_discounts(
        session,
        pagination,
        cache=cache,
        is_active=is_active,
        channel=channel,
        search=search,
    )


@router.get("/{discount_id}", response_model=DataResponse[DiscountRead])
async def get_discount_route(discount_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await get_discount_by_id(session, discount_id, cache)


@router.patch("/{discount_id}", response_model=DataResponse[DiscountRead])
async def update_discount_route(discount_id: uuid.UUID, data: DiscountUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_discount(session, discount_id, data, cache)


@router.delete("/{discount_id}", response_model=MessageResponse)
async def delete_discount_route(discount_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await delete_discount(session, discount_id, cache)


@router.get(
    "/{discount_id}/usages",
    response_model=DataResponse[PaginatedResponse[DiscountUsageRead]],
)
async def list_discount_usages_route(discount_id: uuid.UUID, session: SessionDep, pagination: PaginationDep) -> CustomResponse:
    return await list_discount_usages(session, discount_id, pagination)
