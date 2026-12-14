import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import Select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from sales.models import (
    DeliveryTracking,
    POSShift,
    PaymentMethod,
    Sale,
    SaleChannel,
    SaleItem,
    SaleStatus,
    SaleTag,
)
from sales.schema import (
    DeliveryRead,
    SaleRead,
    SalesDashboardDay,
    SalesDashboardRead,
    SalesMetricSummary,
    SaleTagRead,
    ZReportRead,
)

SALE_CACHE_TTL_SECONDS = 300
SALES_LIST_CACHE_TTL_SECONDS = 60
SALES_LIST_VERSION_KEY = "sales:list:version"
SALE_TAGS_LIST_VERSION_KEY = "sales:tags:list:version"


@dataclass(slots=True)
class _SalesMetrics:
    order_count: int = 0
    gross_revenue: Decimal = Decimal("0.00")
    total_discounts: Decimal = Decimal("0.00")
    net_revenue: Decimal = Decimal("0.00")
    tax_collected: Decimal = Decimal("0.00")
    cost_of_goods_sold: Decimal = Decimal("0.00")

    def add_sales(
        self,
        order_count: int,
        sale_discounts: Decimal,
        tax_collected: Decimal,
        net_revenue: Decimal,
    ) -> None:
        self.order_count += order_count
        self.total_discounts += sale_discounts
        self.tax_collected += tax_collected
        self.net_revenue += net_revenue

    def add_items(
        self,
        gross_revenue: Decimal,
        item_discounts: Decimal,
        cost_of_goods_sold: Decimal,
    ) -> None:
        self.gross_revenue += gross_revenue
        self.total_discounts += item_discounts
        self.cost_of_goods_sold += cost_of_goods_sold

    def merge(self, other: "_SalesMetrics") -> None:
        self.order_count += other.order_count
        self.gross_revenue += other.gross_revenue
        self.total_discounts += other.total_discounts
        self.net_revenue += other.net_revenue
        self.tax_collected += other.tax_collected
        self.cost_of_goods_sold += other.cost_of_goods_sold

    def to_summary(self) -> SalesMetricSummary:
        gross_profit = self.net_revenue - self.cost_of_goods_sold
        average_order_value = (
            self.net_revenue / self.order_count
            if self.order_count
            else Decimal("0.00")
        )
        gross_margin_percent = (
            gross_profit * Decimal("100.00") / self.net_revenue
            if self.net_revenue
            else Decimal("0.00")
        )
        return SalesMetricSummary(
            order_count=self.order_count,
            gross_revenue=self.gross_revenue,
            total_discounts=self.total_discounts,
            net_revenue=self.net_revenue,
            tax_collected=self.tax_collected,
            cost_of_goods_sold=self.cost_of_goods_sold,
            gross_profit=gross_profit,
            gross_margin_percent=gross_margin_percent.quantize(Decimal("0.01")),
            average_order_value=average_order_value.quantize(Decimal("0.01")),
        )


def _dashboard_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value)


def _decimal_or_zero(value: Decimal | None) -> Decimal:
    return value if value is not None else Decimal("0.00")


def sale_cache_key(sale_id: uuid.UUID) -> str:
    return f"sales:sale:{sale_id}"


def sale_receipt_cache_key(receipt_number: str) -> str:
    return f"sales:receipt:{receipt_number.strip().upper()}"


async def invalidate_sale_cache(cache: CacheBackend | None, sale_id: uuid.UUID | None = None, receipt_number: str | None = None) -> None:
    """Invalidate single-sale, receipt-number, and sales list caches after a commit."""
    if cache is None:
        return
    keys = [k for k in (
        sale_cache_key(sale_id) if sale_id is not None else None,
        sale_receipt_cache_key(receipt_number) if receipt_number else None,
    ) if k is not None]
    if keys:
        await cache.delete(*keys)
    await cache.incr(SALES_LIST_VERSION_KEY)


async def invalidate_sale_tag_cache(cache: CacheBackend | None) -> None:
    """Invalidate sale tag list caches after a commit."""
    if cache is None:
        return
    await cache.incr(SALE_TAGS_LIST_VERSION_KEY)
    await cache.incr(SALES_LIST_VERSION_KEY)


def _sale_base_query() -> Select[tuple[Sale]]:
    """Select Sale with its items, tags, and 1:1 delivery tracking eagerly loaded."""
    return select(Sale).options(
        selectinload(Sale.items),
        selectinload(Sale.tags),
        selectinload(Sale.delivery),
    )


async def get_sale_by_id(session: AsyncSession, sale_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch a single sale by ID using cache-aside."""
    key = sale_cache_key(sale_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Sale retrieved successfully",
                data=SaleRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    sale = (
        await session.execute(_sale_base_query().where(Sale.id == sale_id))
    ).scalar_one_or_none()
    if sale is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found"
        )

    sale_read = SaleRead.model_validate(sale)
    if cache is not None:
        await cache.set(key, sale_read.model_dump_json(), ex=SALE_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Sale retrieved successfully",
        data=sale_read,
        status_code=status.HTTP_200_OK,
    )


async def get_sale_by_receipt(session: AsyncSession, receipt_number: str, cache: CacheBackend | None = None) -> CustomResponse:
    """Fetch a single sale by receipt number using cache-aside."""
    cleaned = receipt_number.strip().upper()
    key = sale_receipt_cache_key(cleaned)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Sale retrieved successfully",
                data=SaleRead.model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    sale = (
        await session.execute(_sale_base_query().where(Sale.receipt_number == cleaned))
    ).scalar_one_or_none()
    if sale is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found"
        )

    sale_read = SaleRead.model_validate(sale)
    if cache is not None:
        await cache.set(key, sale_read.model_dump_json(), ex=SALE_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Sale retrieved successfully",
        data=sale_read,
        status_code=status.HTTP_200_OK,
    )


async def list_sales(session: AsyncSession, params: PaginationParams, cache: CacheBackend | None = None, channel: SaleChannel | None = None, status_filter: SaleStatus | None = None, customer_id: uuid.UUID | None = None, search: str | None = None) -> CustomResponse:
    """Return paginated sales with channel/status/customer filters and versioned caching."""
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(SALES_LIST_VERSION_KEY)) or "0"
        q = (search or "").strip().lower()
        ch = channel.value if channel is not None else "all"
        st = status_filter.value if status_filter is not None else "all"
        list_key = (
            f"sales:list:v{version}:p={params.page}:s={params.page_size}"
            f":ch={ch}:st={st}:cust={customer_id}:q={q}"
        )
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Sales retrieved successfully",
                data=PaginatedResponse[SaleRead].model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = _sale_base_query().order_by(Sale.created_at.desc())
    if channel is not None:
        stmt = stmt.where(Sale.channel == channel)
    if status_filter is not None:
        stmt = stmt.where(Sale.status == status_filter)
    if customer_id is not None:
        stmt = stmt.where(Sale.customer_id == customer_id)
    if search:
        stmt = stmt.where(Sale.receipt_number.ilike(f"%{search.strip()}%"))

    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[SaleRead](
        items=[SaleRead.model_validate(s) for s in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(list_key, response_data.model_dump_json(), ex=SALES_LIST_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Sales retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def get_sales_dashboard(
    session: AsyncSession,
    start_date: date | None = None,
    end_date: date | None = None,
) -> CustomResponse:
    """Summarize completed POS and e-commerce sales, defaulting to the last 30 days."""
    resolved_end = end_date or datetime.now(timezone.utc).date()
    resolved_start = start_date or (resolved_end - timedelta(days=29))
    if resolved_start > resolved_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_date must be on or before end_date",
        )

    start_at = datetime.combine(
        resolved_start, datetime.min.time(), tzinfo=timezone.utc
    )
    end_at = datetime.combine(
        resolved_end + timedelta(days=1),
        datetime.min.time(),
        tzinfo=timezone.utc,
    )
    date_expression = func.date(Sale.created_at)
    sale_filters = (
        Sale.status == SaleStatus.COMPLETED,
        Sale.created_at >= start_at,
        Sale.created_at < end_at,
    )

    sales_rows = (
        await session.execute(
            select(
                date_expression.label("sale_date"),
                Sale.channel,
                func.count(Sale.id).label("order_count"),
                func.sum(Sale.discount_amount).label("sale_discounts"),
                func.sum(Sale.tax_amount).label("tax_collected"),
                func.sum(Sale.total_amount - Sale.tax_amount).label("net_revenue"),
            )
            .where(*sale_filters)
            .group_by(date_expression, Sale.channel)
        )
    ).all()
    item_rows = (
        await session.execute(
            select(
                date_expression.label("sale_date"),
                Sale.channel,
                func.sum(SaleItem.unit_price * SaleItem.quantity).label("gross_revenue"),
                func.sum(SaleItem.discount_amount).label("item_discounts"),
                func.sum(SaleItem.cost_price * SaleItem.quantity).label(
                    "cost_of_goods_sold"
                ),
            )
            .join(Sale, Sale.id == SaleItem.sale_id)
            .where(*sale_filters)
            .group_by(date_expression, Sale.channel)
        )
    ).all()

    metrics_by_day_and_channel: dict[tuple[date, SaleChannel], _SalesMetrics] = {}
    for row in sales_rows:
        key = (_dashboard_date(row.sale_date), row.channel)
        metrics = metrics_by_day_and_channel.setdefault(key, _SalesMetrics())
        metrics.add_sales(
            order_count=row.order_count,
            sale_discounts=_decimal_or_zero(row.sale_discounts),
            tax_collected=_decimal_or_zero(row.tax_collected),
            net_revenue=_decimal_or_zero(row.net_revenue),
        )
    for row in item_rows:
        key = (_dashboard_date(row.sale_date), row.channel)
        metrics = metrics_by_day_and_channel.setdefault(key, _SalesMetrics())
        metrics.add_items(
            gross_revenue=_decimal_or_zero(row.gross_revenue),
            item_discounts=_decimal_or_zero(row.item_discounts),
            cost_of_goods_sold=_decimal_or_zero(row.cost_of_goods_sold),
        )

    totals = _SalesMetrics()
    channel_totals = {channel: _SalesMetrics() for channel in SaleChannel}
    daily_totals: dict[date, _SalesMetrics] = {}
    for (sale_date, channel), metrics in metrics_by_day_and_channel.items():
        totals.merge(metrics)
        channel_totals[channel].merge(metrics)
        daily_totals.setdefault(sale_date, _SalesMetrics()).merge(metrics)

    report = SalesDashboardRead(
        start_date=resolved_start,
        end_date=resolved_end,
        **totals.to_summary().model_dump(),
        by_channel={
            channel: metrics.to_summary()
            for channel, metrics in channel_totals.items()
        },
        daily=[
            SalesDashboardDay(
                date=sale_date,
                **metrics.to_summary().model_dump(),
            )
            for sale_date, metrics in sorted(daily_totals.items())
        ],
    )
    return CustomResponse(
        message="Sales dashboard retrieved successfully",
        data=report,
        status_code=status.HTTP_200_OK,
    )


async def list_sale_tags(session: AsyncSession, params: PaginationParams, cache: CacheBackend | None = None) -> CustomResponse:
    """Return paginated sale tags with versioned caching."""
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(SALE_TAGS_LIST_VERSION_KEY)) or "0"
        list_key = f"sales:tags:list:v{version}:p={params.page}:s={params.page_size}"
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Sale tags retrieved successfully",
                data=PaginatedResponse[SaleTagRead].model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = select(SaleTag).order_by(SaleTag.name)
    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[SaleTagRead](
        items=[SaleTagRead.model_validate(t) for t in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(list_key, response_data.model_dump_json(), ex=SALES_LIST_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Sale tags retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def get_delivery_by_tracking(session: AsyncSession, tracking_number: str) -> CustomResponse:
    """Look up delivery & shipment status by tracking number."""
    cleaned = tracking_number.strip().upper()
    delivery = (
        await session.execute(
            select(DeliveryTracking).where(DeliveryTracking.tracking_number == cleaned)
        )
    ).scalar_one_or_none()
    if delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tracking number not found"
        )
    return CustomResponse(
        message="Delivery tracking retrieved successfully",
        data=DeliveryRead.model_validate(delivery),
        status_code=status.HTTP_200_OK,
    )


async def get_shift_z_report(session: AsyncSession, shift_id: uuid.UUID) -> CustomResponse:
    """Compute a POS shift Z-report summarizing sales and cash reconciliation."""
    shift = (
        await session.execute(select(POSShift).where(POSShift.id == shift_id))
    ).scalar_one_or_none()
    if shift is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="POS shift not found"
        )

    end_time = shift.closed_at or datetime.now(timezone.utc)
    stmt = (
        select(Sale)
        .where(Sale.channel == SaleChannel.POS)
        .where(Sale.cashier_id == shift.cashier_id)
        .where(Sale.status == SaleStatus.COMPLETED)
        .where(Sale.created_at >= shift.opened_at)
        .where(Sale.created_at <= end_time)
    )
    sales = list((await session.execute(stmt)).scalars().all())

    by_method: dict[str, Decimal] = {m.value: Decimal("0.00") for m in PaymentMethod}
    gross_sales = Decimal("0.00")
    total_discounts = Decimal("0.00")
    total_tax = Decimal("0.00")
    net_sales = Decimal("0.00")

    for s in sales:
        gross_sales += s.subtotal
        total_discounts += s.discount_amount
        total_tax += s.tax_amount
        net_sales += s.total_amount
        by_method[s.payment_method.value] += s.total_amount

    expected_cash = shift.expected_cash if shift.expected_cash is not None else (
        shift.opening_float + by_method[PaymentMethod.CASH.value]
    )

    report = ZReportRead(
        shift_id=shift.id,
        cashier_id=shift.cashier_id,
        status=shift.status,
        opened_at=shift.opened_at,
        closed_at=shift.closed_at,
        total_sales_count=len(sales),
        gross_sales=gross_sales,
        total_discounts=total_discounts,
        total_tax=total_tax,
        net_sales=net_sales,
        totals_by_payment_method=by_method,
        opening_float=shift.opening_float,
        expected_cash=expected_cash,
        closing_cash_counted=shift.closing_cash_counted,
        variance=shift.variance,
    )
    return CustomResponse(
        message="POS Z-report generated successfully",
        data=report,
        status_code=status.HTTP_200_OK,
    )
