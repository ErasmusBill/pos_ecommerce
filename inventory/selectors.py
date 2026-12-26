import uuid

from fastapi import HTTPException, status
from sqlalchemy import Select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from inventory.models import AuditStock, Category, InventoryTransaction, Product
from inventory.schema import (
    AuditStockRead,
    CategoryRead,
    InventoryTransactionRead,
    ProductRead,
    StorefrontProductRead,
)

ITEM_CACHE_TTL_SECONDS = 300
LIST_CACHE_TTL_SECONDS = 60
PRODUCTS_LIST_VERSION_KEY = "inventory:products:list:version"
CATEGORIES_LIST_VERSION_KEY = "inventory:categories:list:version"


def product_cache_key(product_id: uuid.UUID) -> str:
    return f"inventory:product:{product_id}"


def product_code_cache_key(code: str) -> str:
    return f"inventory:product:code:{code.strip()}"


def category_cache_key(category_id: uuid.UUID) -> str:
    return f"inventory:category:{category_id}"


async def invalidate_product_cache(cache: CacheBackend | None, product_id: uuid.UUID | None = None, sku: str | None = None, barcode: str | None = None) -> None:
    """Invalidate single-product, POS code, and product list caches after a commit."""
    if cache is None:
        return
    keys = [k for k in (
        product_cache_key(product_id) if product_id is not None else None,
        product_code_cache_key(sku) if sku else None,
        product_code_cache_key(barcode) if barcode else None,
    ) if k is not None]
    if keys:
        await cache.delete(*keys)
    await cache.incr(PRODUCTS_LIST_VERSION_KEY)


async def invalidate_category_cache(cache: CacheBackend | None, category_id: uuid.UUID | None = None) -> None:
    """Invalidate single-category and category/product/service list caches after a commit."""
    if cache is None:
        return
    if category_id is not None:
        await cache.delete(category_cache_key(category_id))
    await cache.incr(CATEGORIES_LIST_VERSION_KEY)
    await cache.incr(PRODUCTS_LIST_VERSION_KEY)
    await cache.incr("services:list:version")


def _product_base_query() -> Select[tuple[Product]]:
    """Select Product with its Category eagerly loaded."""
    return select(Product).options(selectinload(Product.category))


async def get_category_by_id(session: AsyncSession, category_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch a single category by ID using cache-aside."""
    key = category_cache_key(category_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Category retrieved successfully",
                data=CategoryRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    category = (
        await session.execute(select(Category).where(Category.id == category_id))
    ).scalar_one_or_none()
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
        )

    cat_read = CategoryRead.model_validate(category)
    if cache is not None:
        await cache.set(key, cat_read.model_dump_json(), ex=ITEM_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Category retrieved successfully",
        data=cat_read,
        status_code=status.HTTP_200_OK,
    )


async def list_categories(session: AsyncSession, params: PaginationParams, cache: CacheBackend | None = None, search: str | None = None) -> CustomResponse:
    """Return paginated categories with optional search and versioned caching."""
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(CATEGORIES_LIST_VERSION_KEY)) or "0"
        q = (search or "").strip().lower()
        list_key = f"inventory:categories:list:v{version}:p={params.page}:s={params.page_size}:q={q}"
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Categories retrieved successfully",
                data=PaginatedResponse[CategoryRead].model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = select(Category).order_by(Category.name)
    if search:
        stmt = stmt.where(Category.name.ilike(f"%{search.strip()}%"))

    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[CategoryRead](
        items=[CategoryRead.model_validate(c) for c in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(list_key, response_data.model_dump_json(), ex=LIST_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Categories retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def get_product_by_id(
    session: AsyncSession,
    product_id: uuid.UUID,
    cache: CacheBackend | None = None,
    storefront: bool = False,
) -> CustomResponse:
    """Fetch a single product by ID using cache-aside."""
    key = product_cache_key(product_id)
    if cache is not None and not storefront:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Product retrieved successfully",
                data=ProductRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = _product_base_query().where(Product.id == product_id)
    if storefront:
        stmt = stmt.where(Product.is_active.is_(True))
    matches = list((await session.execute(stmt.limit(2))).scalars().all())
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )
    if len(matches) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Product code matches multiple products",
        )
    product = matches[0]

    read_schema = StorefrontProductRead if storefront else ProductRead
    prod_read = read_schema.model_validate(product)
    if cache is not None and not storefront:
        await cache.set(key, prod_read.model_dump_json(), ex=ITEM_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Product retrieved successfully",
        data=prod_read,
        status_code=status.HTTP_200_OK,
    )


async def get_product_by_code(session: AsyncSession, code: str, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch a product by SKU or barcode (fast POS scanner lookup)."""
    key = product_code_cache_key(code)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Product retrieved successfully",
                data=ProductRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    cleaned = code.strip()
    stmt = _product_base_query().where(
        or_(Product.sku == cleaned, Product.barcode == cleaned)
    )
    product = (await session.execute(stmt)).scalar_one_or_none()
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    prod_read = ProductRead.model_validate(product)
    if cache is not None:
        await cache.set(key, prod_read.model_dump_json(), ex=ITEM_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Product retrieved successfully",
        data=prod_read,
        status_code=status.HTTP_200_OK,
    )


async def list_products(
    session: AsyncSession,
    params: PaginationParams,
    cache: CacheBackend | None = None,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    low_stock_only: bool = False,
    storefront: bool = False,
) -> CustomResponse:
    """Return paginated products with filters and versioned caching."""
    read_schema = StorefrontProductRead if storefront else ProductRead
    response_schema = (
        PaginatedResponse[StorefrontProductRead]
        if storefront
        else PaginatedResponse[ProductRead]
    )
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(PRODUCTS_LIST_VERSION_KEY)) or "0"
        q = (search or "").strip().lower()
        list_key = (
            f"inventory:products:list:v{version}:p={params.page}:s={params.page_size}"
            f":q={q}:cat={category_id}:active={is_active}:low={low_stock_only}"
            f":storefront={storefront}"
        )
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Products retrieved successfully",
                data=response_schema.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = _product_base_query().order_by(Product.created_at.desc())
    if search:
        pattern = f"%{search.strip()}%"
        if storefront:
            stmt = stmt.where(
                or_(
                    Product.name.ilike(pattern),
                    Product.description.ilike(pattern),
                )
            )
        else:
            stmt = stmt.where(
                or_(
                    Product.name.ilike(pattern),
                    Product.sku.ilike(pattern),
                    Product.barcode.ilike(pattern),
                )
            )
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if storefront:
        stmt = stmt.where(Product.is_active.is_(True))
    elif is_active is not None:
        stmt = stmt.where(Product.is_active == is_active)
    if low_stock_only and not storefront:
        stmt = stmt.where(Product.quantity <= Product.reorder_level)

    page_result = await paginate(session, stmt, params)
    response_data = response_schema(
        items=[read_schema.model_validate(p) for p in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(list_key, response_data.model_dump_json(), ex=LIST_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Products retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def list_product_transactions(session: AsyncSession, product_id: uuid.UUID, params: PaginationParams) -> CustomResponse:
    """Return paginated stock movement history for a product."""
    stmt = (
        select(InventoryTransaction)
        .where(InventoryTransaction.product_id == product_id)
        .order_by(InventoryTransaction.occurred_at.desc())
    )
    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[InventoryTransactionRead](
        items=[InventoryTransactionRead.model_validate(t) for t in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )
    return CustomResponse(
        message="Inventory transactions retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def list_product_audits(session: AsyncSession, product_id: uuid.UUID, params: PaginationParams) -> CustomResponse:
    """Return paginated stocktake audit records for a product."""
    stmt = (
        select(AuditStock)
        .where(AuditStock.product_id == product_id)
        .order_by(AuditStock.audit_date.desc())
    )
    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[AuditStockRead](
        items=[AuditStockRead.model_validate(a) for a in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )
    return CustomResponse(
        message="Stock audits retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )
