import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sales.models import (
    DeliveryStatus,
    PaymentMethod,
    SaleChannel,
    SaleItemType,
    SaleStatus,
    ShiftStatus,
)


class SaleTagBase(BaseModel):
    """Shared fields for SaleTag schemas."""

    name: str
    description: str | None = None


class SaleTagCreate(SaleTagBase):
    """Schema for creating a sale tag."""


class SaleTagRead(SaleTagBase):
    """Schema for returning a sale tag."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class SaleItemCreate(BaseModel):
    """Line item input for checkout (prices are resolved server-side from Product or Service)."""

    product_id: uuid.UUID | None = None
    service_id: uuid.UUID | None = None
    quantity: int = Field(gt=0)
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=10, decimal_places=2)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

    @model_validator(mode="after")
    def validate_item_target(self) -> "SaleItemCreate":
        if (self.product_id is None) == (self.service_id is None):
            raise ValueError("Provide exactly one of product_id or service_id")
        return self


class SaleItemRead(BaseModel):
    """Schema for returning a snapshotted sale line item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_type: SaleItemType = SaleItemType.PRODUCT
    product_id: uuid.UUID | None = None
    service_id: uuid.UUID | None = None
    product_name: str
    sku: str
    quantity: int
    unit_price: Decimal
    cost_price: Decimal
    discount_amount: Decimal
    line_total: Decimal


class DeliveryCreate(BaseModel):
    """Delivery address and optional carrier/tracking info at checkout."""

    recipient_name: str
    recipient_phone: str
    address_line: str
    city: str
    state: str | None = None
    postal_code: str | None = None
    country: str
    carrier: str | None = None
    tracking_number: str | None = None
    delivery_notes: str | None = None


class DeliveryUpdate(BaseModel):
    """Partial update for delivery status, tracking number, or address."""

    status: DeliveryStatus | None = None
    tracking_number: str | None = None
    carrier: str | None = None
    recipient_name: str | None = None
    recipient_phone: str | None = None
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    delivery_notes: str | None = None


class DeliveryRead(BaseModel):
    """Schema for returning delivery and tracking details."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sale_id: uuid.UUID
    tracking_number: str | None
    carrier: str | None
    status: DeliveryStatus
    recipient_name: str
    recipient_phone: str
    address_line: str
    city: str
    state: str | None
    postal_code: str | None
    country: str
    delivery_notes: str | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SaleCreate(BaseModel):
    """Checkout payload for creating a POS or e-commerce sale."""

    channel: SaleChannel
    customer_id: uuid.UUID | None = None
    cashier_id: uuid.UUID | None = None
    discount_code: str | None = None
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    payment_method: PaymentMethod = PaymentMethod.CASH
    amount_paid: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    notes: str | None = None
    items: list[SaleItemCreate] = Field(min_length=1)
    tag_ids: list[uuid.UUID] = Field(default_factory=list)
    delivery: DeliveryCreate | None = None
    idempotency_key: str | None = Field(
        default=None,
        min_length=16,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
        description="Client-generated unique key. Reuse the same key when retrying the same sale.",
    )
    offline_sync: bool = False
    client_created_at: datetime | None = None

    @model_validator(mode="after")
    def validate_offline_sync(self) -> "SaleCreate":
        if self.offline_sync:
            if self.channel != SaleChannel.POS:
                raise ValueError("Offline sync is supported for POS sales only")
            if self.idempotency_key is None or self.client_created_at is None:
                raise ValueError("Offline POS sales require idempotency_key and client_created_at")
            if self.client_created_at.tzinfo is None:
                raise ValueError("client_created_at must include a timezone")
            if any(item.unit_price is None for item in self.items):
                raise ValueError("Offline POS sales require each item's cached unit_price")
        elif self.client_created_at is not None or any(item.unit_price is not None for item in self.items):
            raise ValueError("Client timestamps and prices are accepted only for offline POS sync")
        return self


class SaleStatusUpdate(BaseModel):
    """Schema for updating sale status (e.g. completing pending order or refunding)."""

    status: SaleStatus


class SaleRead(BaseModel):
    """Schema for returning a sale receipt with its items and tags."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    receipt_number: str
    channel: SaleChannel
    status: SaleStatus
    customer_id: uuid.UUID | None
    cashier_id: uuid.UUID | None
    subtotal: Decimal
    discount_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    payment_method: PaymentMethod
    amount_paid: Decimal
    change_given: Decimal
    notes: str | None
    created_at: datetime
    updated_at: datetime
    idempotency_key: str | None = None
    offline_sync: bool = False
    client_created_at: datetime | None = None
    items: list[SaleItemRead] = Field(default_factory=list)
    tags: list[SaleTagRead] = Field(default_factory=list)
    delivery: DeliveryRead | None = None


class POSShiftOpenRequest(BaseModel):
    """Payload to open a POS register shift."""

    cashier_id: uuid.UUID
    opening_float: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    notes: str | None = None


class POSShiftCloseRequest(BaseModel):
    """Payload to close an open POS register shift."""

    closing_cash_counted: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    notes: str | None = None


class POSShiftRead(BaseModel):
    """Schema for returning a POS shift."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    cashier_id: uuid.UUID
    status: ShiftStatus
    opening_float: Decimal
    closing_cash_counted: Decimal | None
    expected_cash: Decimal | None
    variance: Decimal | None
    opened_at: datetime
    closed_at: datetime | None
    notes: str | None


class ZReportRead(BaseModel):
    """Daily / shift Z-report summary for POS reconciliation."""

    shift_id: uuid.UUID
    cashier_id: uuid.UUID
    status: ShiftStatus
    opened_at: datetime
    closed_at: datetime | None
    total_sales_count: int
    gross_sales: Decimal
    total_discounts: Decimal
    total_tax: Decimal
    net_sales: Decimal
    totals_by_payment_method: dict[str, Decimal]
    opening_float: Decimal
    expected_cash: Decimal
    closing_cash_counted: Decimal | None
    variance: Decimal | None


class SalesMetricSummary(BaseModel):
    """Revenue and gross-profit metrics for a group of completed sales."""

    order_count: int
    gross_revenue: Decimal
    total_discounts: Decimal
    net_revenue: Decimal
    tax_collected: Decimal
    cost_of_goods_sold: Decimal
    gross_profit: Decimal
    gross_margin_percent: Decimal
    average_order_value: Decimal


class SalesDashboardDay(SalesMetricSummary):
    """Completed-sale metrics for one calendar day."""

    date: date


class SalesDashboardRead(SalesMetricSummary):
    """Dashboard metrics across channels for an inclusive date range."""

    start_date: date
    end_date: date
    by_channel: dict[SaleChannel, SalesMetricSummary]
    daily: list[SalesDashboardDay]
