import uuid
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

from common.models import TenantScoped
from common.tenancy import TenantScopedLink
from inventory.models import Category, Product
from sales.models import SaleChannel


class DiscountType(str, Enum):
    """How the discount value is calculated."""

    PERCENTAGE = "percentage"
    FIXED_AMOUNT = "fixed_amount"


class DiscountScope(str, Enum):
    """What the discount applies to."""

    ORDER = "order"
    PRODUCT = "product"
    CATEGORY = "category"


class DiscountProductLink(TenantScopedLink, SQLModel, table=True):
    """Association table targeting specific products for a discount."""

    __tablename__ = "discount_product_links"

    discount_id: uuid.UUID = Field(foreign_key="discounts.id", primary_key=True)
    product_id: uuid.UUID = Field(foreign_key="products.id", primary_key=True)

    def __repr__(self) -> str:
        return f"<DiscountProductLink(discount_id={self.discount_id}, product_id={self.product_id})>"


class DiscountCategoryLink(TenantScopedLink, SQLModel, table=True):
    """Association table targeting specific categories for a discount."""

    __tablename__ = "discount_category_links"

    discount_id: uuid.UUID = Field(foreign_key="discounts.id", primary_key=True)
    category_id: uuid.UUID = Field(foreign_key="categories.id", primary_key=True)


    def __repr__(self) -> str:
        return f"<DiscountCategoryLink(discount_id={self.discount_id}, category_id={self.category_id})>"


class Discount(TenantScoped, table=True):
    """Promotional rule or coupon code for POS and e-commerce."""

    __tablename__ = "discounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_discounts_tenant_code"),
    )

    name: str = Field(index=True)
    code: str | None = Field(default=None, index=True)
    description: str | None = None
    discount_type: DiscountType
    value: Decimal = Field(max_digits=10, decimal_places=2)
    scope: DiscountScope = Field(default=DiscountScope.ORDER)
    channel: SaleChannel | None = None
    min_order_amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    max_discount_amount: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    usage_limit: int | None = None
    usage_count: int = Field(default=0)
    is_active: bool = Field(default=True)

    products: list[Product] = Relationship(link_model=DiscountProductLink)
    categories: list[Category] = Relationship(link_model=DiscountCategoryLink)
    usages: list["DiscountUsage"] = Relationship(
        back_populates="discount",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )

    def __repr__(self) -> str:
        return f"<Discount(id={self.id}, name={self.name}, code={self.code}, discount_type={self.discount_type}, value={self.value}, scope={self.scope})>"


class DiscountUsage(TenantScoped, table=True):
    """Audit record of a discount applied to a sale."""

    __tablename__ = "discount_usages"

    discount_id: uuid.UUID = Field(foreign_key="discounts.id")
    sale_id: uuid.UUID = Field(foreign_key="sales.id")
    customer_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    discount_amount: Decimal = Field(max_digits=12, decimal_places=2)
    used_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    discount: Discount = Relationship(back_populates="usages")

    def __repr__(self) -> str:
        return f"<DiscountUsage(discount_id={self.discount_id}, sale_id={self.sale_id}, customer_id={self.customer_id}, discount_amount={self.discount_amount})>"