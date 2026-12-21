import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from inventory.models import TransactionType


class CategoryBase(BaseModel):
    """Shared fields for Category schemas."""

    name: str
    description: str | None = None


class CategoryCreate(CategoryBase):
    """Schema for creating a product category."""


class CategoryUpdate(BaseModel):
    """Schema for partially updating a category."""

    name: str | None = None
    description: str | None = None


class CategoryRead(CategoryBase):
    """Schema for returning a category."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    image_url: str | None = None
    blurhash: str | None = None
    thumbnail: str | None = None
    created_at: datetime
    updated_at: datetime


class ProductBase(BaseModel):
    """Shared fields for Product schemas."""

    sku: str
    barcode: str | None = None
    name: str
    description: str | None = None
    reorder_level: int = Field(default=0, ge=0)
    cost_price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    selling_price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    is_active: bool = True
    category_id: uuid.UUID


class ProductCreate(ProductBase):
    """Schema for creating a product with optional initial stock."""

    sku: str | None = None
    quantity: int = Field(default=0, ge=0)


class ProductUpdate(BaseModel):
    """Schema for partially updating a product (stock changes go through transactions)."""

    sku: str | None = None
    barcode: str | None = None
    name: str | None = None
    description: str | None = None
    reorder_level: int | None = Field(default=None, ge=0)
    cost_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    selling_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    is_active: bool | None = None
    category_id: uuid.UUID | None = None


class ProductRead(ProductBase):
    """Schema for returning a product with its category."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    quantity: int
    image_url: str | None = None
    blurhash: str | None = None
    thumbnail: str | None = None
    created_at: datetime
    updated_at: datetime
    category: CategoryRead | None = None


class StorefrontProductRead(BaseModel):
    """Public product fields used by tenant storefronts."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    selling_price: Decimal
    category_id: uuid.UUID
    image_url: str | None
    blurhash: str | None
    thumbnail: str | None
    category: CategoryRead | None = None


class InventoryTransactionCreate(BaseModel):
    """Schema for recording a stock movement."""

    product_id: uuid.UUID
    quantity: int = Field(gt=0)
    transaction_type: TransactionType


class InventoryReceiveCreate(BaseModel):
    """Receive stock by scanning a product once and entering the unit count."""

    code: str = Field(min_length=1, max_length=128)
    quantity: int = Field(ge=1, le=1_000_000)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A barcode or SKU is required")
        return normalized


class InventoryTransactionRead(BaseModel):
    """Schema for returning a stock movement record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    quantity: int
    transaction_type: TransactionType
    occurred_at: datetime
    created_at: datetime


class InventoryReceiveRead(BaseModel):
    """Product and ledger result of receiving stock from a scanned code."""

    product: ProductRead
    transaction: InventoryTransactionRead


class AuditStockCreate(BaseModel):
    """Schema for recording a physical stocktake audit."""

    product_id: uuid.UUID
    audited_quantity: int = Field(ge=0)
    audit_date: date | None = None


class AuditStockRead(BaseModel):
    """Schema for returning a stocktake audit record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    audited_quantity: int
    audit_date: date
    created_at: datetime
