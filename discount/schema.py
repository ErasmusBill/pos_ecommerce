import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from discount.models import DiscountScope, DiscountType
from sales.models import SaleChannel


class DiscountBase(BaseModel):
    """Shared fields for Discount schemas."""

    name: str
    code: str | None = None
    description: str | None = None
    discount_type: DiscountType
    value: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    scope: DiscountScope = DiscountScope.ORDER
    channel: SaleChannel | None = None
    min_order_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    max_discount_amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    usage_limit: int | None = Field(default=None, gt=0)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_percentage_and_dates(self) -> "DiscountBase":
        if self.discount_type == DiscountType.PERCENTAGE and self.value > Decimal("100.00"):
            raise ValueError("Percentage discount value cannot exceed 100")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        if self.code is not None:
            self.code = self.code.strip().upper() or None
        return self


class DiscountCreate(DiscountBase):
    """Schema for creating a discount rule or promo code."""

    product_ids: list[uuid.UUID] = Field(default_factory=list)
    category_ids: list[uuid.UUID] = Field(default_factory=list)


class DiscountUpdate(BaseModel):
    """Schema for partially updating a discount."""

    name: str | None = None
    code: str | None = None
    description: str | None = None
    discount_type: DiscountType | None = None
    value: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    scope: DiscountScope | None = None
    channel: SaleChannel | None = None
    min_order_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    max_discount_amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    usage_limit: int | None = Field(default=None, gt=0)
    is_active: bool | None = None
    product_ids: list[uuid.UUID] | None = None
    category_ids: list[uuid.UUID] | None = None


class DiscountRead(BaseModel):
    """Schema for returning a discount rule."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    code: str | None
    description: str | None
    discount_type: DiscountType
    value: Decimal
    scope: DiscountScope
    channel: SaleChannel | None
    min_order_amount: Decimal
    max_discount_amount: Decimal | None
    starts_at: datetime | None
    ends_at: datetime | None
    usage_limit: int | None
    usage_count: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DiscountValidateItem(BaseModel):
    """Cart/receipt item used when validating product/category-scoped discounts."""

    product_id: uuid.UUID
    category_id: uuid.UUID | None = None
    line_total: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class DiscountValidateRequest(BaseModel):
    """Payload to preview and validate a promo code before checkout."""

    code: str
    channel: SaleChannel
    subtotal: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    items: list[DiscountValidateItem] = Field(default_factory=list)


class DiscountValidationResult(BaseModel):
    """Calculated discount returned by validation."""

    discount_id: uuid.UUID
    code: str | None
    name: str
    discount_type: DiscountType
    discount_amount: Decimal


class DiscountUsageRead(BaseModel):
    """Schema for returning a discount usage audit record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    discount_id: uuid.UUID
    sale_id: uuid.UUID
    customer_id: uuid.UUID | None
    discount_amount: Decimal
    used_at: datetime
