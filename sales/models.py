import uuid
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Optional

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

from common.models import TenantScoped
from common.tenancy import TenantScopedLink


class SaleChannel(str, Enum):
    """Sales channel where the order originated."""

    POS = "pos"
    ECOMMERCE = "ecommerce"


class SaleStatus(str, Enum):
    """Lifecycle status of a sale."""

    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class PaymentMethod(str, Enum):
    """Accepted payment tender methods."""

    CASH = "cash"
    CARD = "card"
    MOBILE_MONEY = "mobile_money"
    BANK_TRANSFER = "bank_transfer"


class DeliveryStatus(str, Enum):
    """Fulfillment and shipping status for a sale."""

    PENDING = "pending"
    PACKED = "packed"
    SHIPPED = "shipped"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    FAILED = "failed"
    RETURNED = "returned"


class SaleTagLink(TenantScopedLink, SQLModel, table=True):
    """Association table linking sales and tags (many-to-many)."""

    __tablename__ = "sale_tag_links"

    sale_id: uuid.UUID = Field(foreign_key="sales.id", primary_key=True)
    tag_id: uuid.UUID = Field(foreign_key="sale_tags.id", primary_key=True)

    def __repr__(self) -> str:
        return f"<SaleTagLink(sale_id={self.sale_id}, tag_id={self.tag_id})>"


class SaleTag(TenantScoped, table=True):
    """Optional label for categorizing sales (e.g. 'vip', 'wholesale', 'promo')."""

    __tablename__ = "sale_tags"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_sale_tags_tenant_name"),
    )

    name: str = Field(index=True)
    description: str | None = None

    sales: list["Sale"] = Relationship(
        back_populates="tags",
        link_model=SaleTagLink,
    )

    def __repr__(self) -> str:
        return f"<SaleTag(id={self.id}, name={self.name})>"


class Sale(TenantScoped, table=True):
    """Unified order / receipt header for both POS and e-commerce."""

    __tablename__ = "sales"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "receipt_number",
            name="uq_sales_tenant_receipt_number",
        ),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_sales_tenant_idempotency_key",
        ),
    )

    receipt_number: str = Field(index=True)
    channel: SaleChannel
    status: SaleStatus = Field(default=SaleStatus.COMPLETED)
    customer_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    cashier_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    subtotal: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    discount_amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    total_amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    payment_method: PaymentMethod = Field(default=PaymentMethod.CASH)
    amount_paid: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    change_given: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    notes: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    idempotency_payload_hash: str | None = Field(default=None, max_length=64)
    offline_sync: bool = Field(default=False)
    client_created_at: datetime | None = None

    items: list["SaleItem"] = Relationship(
        back_populates="sale",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    tags: list["SaleTag"] = Relationship(
        back_populates="sales",
        link_model=SaleTagLink,
    )
    delivery: Optional["DeliveryTracking"] = Relationship(
        back_populates="sale",
        sa_relationship_kwargs={"uselist": False, "cascade": "all, delete-orphan"},
    )

    def __repr__(self) -> str:
        return f"<Sale(id={self.id}, receipt_number={self.receipt_number}, channel={self.channel}, status={self.status}, total_amount={self.total_amount})>"


class ShiftStatus(str, Enum):
    """Status of a POS cashier register shift."""

    OPEN = "open"
    CLOSED = "closed"


class POSShift(TenantScoped, table=True):
    """Cashier register shift tracking opening float, closing cash count, and variance."""

    __tablename__ = "pos_shifts"

    cashier_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    status: ShiftStatus = Field(default=ShiftStatus.OPEN)
    opening_float: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    closing_cash_counted: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    expected_cash: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    variance: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    opened_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    closed_at: datetime | None = None
    notes: str | None = None


    def __repr__(self) -> str:
        return f"<POSShift(id={self.id}, cashier_id={self.cashier_id}, status={self.status}, opened_at={self.opened_at}, closed_at={self.closed_at})>"

class DeliveryTracking(TenantScoped, table=True):
    """Delivery address and shipment tracking linked 1:1 to a Sale."""

    __tablename__ = "delivery_trackings"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "tracking_number",
            name="uq_delivery_tenant_tracking_number",
        ),
    )

    sale_id: uuid.UUID = Field(foreign_key="sales.id", unique=True)
    tracking_number: str | None = Field(default=None, index=True)
    carrier: str | None = None
    status: DeliveryStatus = Field(default=DeliveryStatus.PENDING)
    recipient_name: str
    recipient_phone: str
    address_line: str
    city: str
    state: str | None = None
    postal_code: str | None = None
    country: str
    delivery_notes: str | None = None
    shipped_at: datetime | None = None
    delivered_at: datetime | None = None

    sale: Sale = Relationship(back_populates="delivery")

    def __repr__(self) -> str:
        return f"<DeliveryTracking(id={self.id}, sale_id={self.sale_id}, tracking_number={self.tracking_number}, status={self.status})>"

class SaleItemType(str, Enum):
    """Kind of line item on a Sale."""

    PRODUCT = "product"
    SERVICE = "service"


class SaleItem(TenantScoped, table=True):
    """Line item belonging to a Sale, snapshotting product or service details at checkout."""

    __tablename__ = "sale_items"

    sale_id: uuid.UUID = Field(foreign_key="sales.id")
    item_type: SaleItemType = Field(default=SaleItemType.PRODUCT)
    product_id: uuid.UUID | None = Field(default=None, foreign_key="products.id")
    service_id: uuid.UUID | None = Field(default=None, foreign_key="services.id")
    product_name: str
    sku: str
    quantity: int
    unit_price: Decimal = Field(max_digits=10, decimal_places=2)
    cost_price: Decimal = Field(max_digits=10, decimal_places=2)
    discount_amount: Decimal = Field(default=Decimal("0.00"), max_digits=10, decimal_places=2)
    line_total: Decimal = Field(max_digits=12, decimal_places=2)

    sale: Sale = Relationship(back_populates="items")

    def __repr__(self) -> str:
        return f"<SaleItem(id={self.id}, sale_id={self.sale_id}, item_type={self.item_type}, product_id={self.product_id}, service_id={self.service_id}, quantity={self.quantity}, line_total={self.line_total})>"
