import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.response import CustomResponse, DataResponse, MessageResponse
from dbconfig.db import get_session
from tenancy.dependencies import require_tenant_context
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
    StorefrontProductRead,
)
from inventory.selectors import (
    get_category_by_id,
    get_product_by_code,
    get_product_by_id,
    list_categories,
    list_product_audits,
    list_product_transactions,
    list_products,
)
from inventory.services import (
    create_category,
    create_product,
    delete_category,
    delete_product,
    record_inventory_transaction,
    receive_inventory_by_code,
    record_stock_audit,
    update_category,
    update_product,
    upload_category_image,
    upload_product_image,
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/inventory",
    tags=["inventory"],
    dependencies=[Depends(require_tenant_context)],
)


# --- Category routes ---


@router.post(
    "/categories",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[CategoryRead],
)
async def create_category_route(data: CategoryCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_category(session, data, cache)


@router.get(
    "/categories",
    response_model=DataResponse[PaginatedResponse[CategoryRead]],
)
async def list_categories_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    search: str | None = Query(default=None, description="Search categories by name"),
) -> CustomResponse:
    return await list_categories(session, pagination, cache=cache, search=search)


@router.get("/categories/{category_id}", response_model=DataResponse[CategoryRead])
async def get_category_route(category_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await get_category_by_id(session, category_id, cache)


@router.patch(
    "/categories/{category_id}",
    response_model=DataResponse[CategoryRead],
)
async def update_category_route(category_id: uuid.UUID, data: CategoryUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_category(session, category_id, data, cache)


@router.post(
    "/categories/{category_id}/image",
    response_model=DataResponse[CategoryRead],
)
async def upload_category_image_route(category_id: uuid.UUID, session: SessionDep, cache: CacheDep, file: UploadFile = File(...)) -> CustomResponse:
    return await upload_category_image(session, category_id, file, cache)


@router.delete(
    "/categories/{category_id}",
    response_model=MessageResponse,
)
async def delete_category_route(category_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await delete_category(session, category_id, cache)


# --- Stock transaction, audit & POS lookup routes ---


@router.post(
    "/receive",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[InventoryReceiveRead],
)
async def receive_inventory_route(
    data: InventoryReceiveCreate,
    session: SessionDep,
    cache: CacheDep,
) -> CustomResponse:
    """Scan one product code and receive the entered number of individual units."""
    return await receive_inventory_by_code(session, data, cache)


@router.post(
    "/transactions",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[InventoryTransactionRead],
)
async def record_transaction_route(data: InventoryTransactionCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await record_inventory_transaction(session, data, cache)


@router.post(
    "/audits",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[AuditStockRead],
)
async def record_audit_route(data: AuditStockCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await record_stock_audit(session, data, cache)


@router.get("/lookup/{code}", response_model=DataResponse[ProductRead])
async def lookup_product_route(code: str, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await get_product_by_code(session, code, cache)


# --- Product routes ---


@router.post(
    "/products",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[ProductRead],
)
async def create_product_route(data: ProductCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_product(session, data, cache)


@router.get(
    "/products",
    response_model=DataResponse[
        PaginatedResponse[ProductRead] | PaginatedResponse[StorefrontProductRead]
    ],
)
async def list_products_route(
    request: Request,
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    search: str | None = Query(default=None, description="Search by name, SKU, or barcode"),
    category_id: uuid.UUID | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    low_stock_only: bool = Query(default=False),
) -> CustomResponse:
    return await list_products(
        session,
        pagination,
        cache=cache,
        search=search,
        category_id=category_id,
        is_active=is_active,
        low_stock_only=low_stock_only,
        storefront=request.state.tenant_role in {"guest", "customer"},
    )


@router.get(
    "/products/{product_id}",
    response_model=DataResponse[ProductRead | StorefrontProductRead],
)
async def get_product_route(
    product_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    cache: CacheDep,
) -> CustomResponse:
    return await get_product_by_id(
        session,
        product_id,
        cache,
        storefront=request.state.tenant_role in {"guest", "customer"},
    )


@router.patch(
    "/products/{product_id}",
    response_model=DataResponse[ProductRead],
)
async def update_product_route(product_id: uuid.UUID, data: ProductUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_product(session, product_id, data, cache)


@router.delete(
    "/products/{product_id}",
    response_model=MessageResponse,
)
async def delete_product_route(product_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await delete_product(session, product_id, cache)


@router.post(
    "/products/{product_id}/image",
    response_model=DataResponse[ProductRead],
)
async def upload_product_image_route(product_id: uuid.UUID, session: SessionDep, cache: CacheDep, file: UploadFile = File(...)) -> CustomResponse:
    return await upload_product_image(session, product_id, file, cache)


@router.get(
    "/products/{product_id}/transactions",
    response_model=DataResponse[PaginatedResponse[InventoryTransactionRead]],
)
async def list_product_transactions_route(product_id: uuid.UUID, session: SessionDep, pagination: PaginationDep) -> CustomResponse:
    return await list_product_transactions(session, product_id, pagination)


@router.get(
    "/products/{product_id}/audits",
    response_model=DataResponse[PaginatedResponse[AuditStockRead]],
)
async def list_product_audits_route(product_id: uuid.UUID, session: SessionDep, pagination: PaginationDep) -> CustomResponse:
    return await list_product_audits(session, product_id, pagination)
