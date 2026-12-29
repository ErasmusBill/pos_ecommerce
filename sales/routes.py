import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.rate_limit import rate_limit
from common.response import CustomResponse, DataResponse, MessageResponse
from dbconfig.db import get_session
from tenancy.dependencies import require_tenant_context
from sales.models import SaleChannel, SaleStatus
from sales.schema import (
    DeliveryUpdate,
    DeliveryRead,
    POSShiftCloseRequest,
    POSShiftOpenRequest,
    POSShiftRead,
    SaleCreate,
    SaleRead,
    SaleStatusUpdate,
    SaleTagCreate,
    SaleTagRead,
    SalesDashboardRead,
    ZReportRead,
)
from sales.selectors import (
    get_delivery_by_tracking,
    get_sale_by_id,
    get_sale_by_receipt,
    get_sales_dashboard,
    get_shift_z_report,
    list_sale_tags,
    list_sales,
)
from sales.services import (
    close_pos_shift,
    create_sale,
    create_sale_tag,
    delete_sale,
    open_pos_shift,
    update_sale_delivery,
    update_sale_status,
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/sales",
    tags=["sales"],
    dependencies=[Depends(require_tenant_context)],
)


# --- Tag & Receipt lookup routes (before /{sale_id} to avoid UUID conflicts) ---


@router.post(
    "/tags",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[SaleTagRead],
)
async def create_sale_tag_route(data: SaleTagCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_sale_tag(session, data, cache)


@router.get(
    "/tags",
    response_model=DataResponse[PaginatedResponse[SaleTagRead]],
)
async def list_sale_tags_route(session: SessionDep, pagination: PaginationDep, cache: CacheDep) -> CustomResponse:
    return await list_sale_tags(session, pagination, cache)


@router.get(
    "/receipt/{receipt_number}",
    response_model=DataResponse[SaleRead],
)
async def get_sale_by_receipt_route(receipt_number: str, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await get_sale_by_receipt(session, receipt_number, cache)


@router.get(
    "/tracking/{tracking_number}",
    response_model=DataResponse[DeliveryRead],
)
async def get_delivery_by_tracking_route(tracking_number: str, session: SessionDep) -> CustomResponse:
    return await get_delivery_by_tracking(session, tracking_number)


# --- POS Shift & Z-report routes ---


@router.post(
    "/shifts/open",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[POSShiftRead],
)
async def open_pos_shift_route(data: POSShiftOpenRequest, session: SessionDep) -> CustomResponse:
    return await open_pos_shift(session, data)


@router.post(
    "/shifts/{shift_id}/close",
    response_model=DataResponse[POSShiftRead],
)
async def close_pos_shift_route(shift_id: uuid.UUID, data: POSShiftCloseRequest, session: SessionDep) -> CustomResponse:
    return await close_pos_shift(session, shift_id, data)


@router.get(
    "/shifts/{shift_id}/z-report",
    response_model=DataResponse[ZReportRead],
)
async def get_shift_z_report_route(shift_id: uuid.UUID, session: SessionDep) -> CustomResponse:
    return await get_shift_z_report(session, shift_id)


@router.get(
    "/dashboard",
    response_model=DataResponse[SalesDashboardRead],
)
async def get_sales_dashboard_route(
    session: SessionDep,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
) -> CustomResponse:
    return await get_sales_dashboard(session, start_date, end_date)


# --- Sale / Order routes ---


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit())],
    response_model=DataResponse[SaleRead],
    responses={200: {"model": DataResponse[SaleRead], "description": "Previously synchronized sale returned for an idempotent retry."}},
)
async def create_sale_route(data: SaleCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_sale(session, data, cache)


@router.get(
    "",
    response_model=DataResponse[PaginatedResponse[SaleRead]],
)
async def list_sales_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    channel: SaleChannel | None = Query(default=None),
    status_filter: SaleStatus | None = Query(default=None, alias="status"),
    customer_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None, description="Search by receipt number"),
) -> CustomResponse:
    return await list_sales(
        session,
        pagination,
        cache=cache,
        channel=channel,
        status_filter=status_filter,
        customer_id=customer_id,
        search=search,
    )


@router.get("/{sale_id}", response_model=DataResponse[SaleRead])
async def get_sale_route(sale_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await get_sale_by_id(session, sale_id, cache)


@router.patch(
    "/{sale_id}/status",
    response_model=DataResponse[SaleRead],
)
async def update_sale_status_route(sale_id: uuid.UUID, data: SaleStatusUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_sale_status(session, sale_id, data, cache)


@router.patch(
    "/{sale_id}/delivery",
    response_model=DataResponse[DeliveryRead],
)
async def update_sale_delivery_route(sale_id: uuid.UUID, data: DeliveryUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_sale_delivery(session, sale_id, data, cache)


@router.delete(
    "/{sale_id}",
    response_model=MessageResponse,
)
async def delete_sale_route(sale_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await delete_sale(session, sale_id, cache)
