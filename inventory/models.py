import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Relationship

from common.models import TenantScoped


class TransactionType(str, Enum):
    """Allowed inventory stock movement types."""

    ADDITION = "addition"
    REMOVAL = "removal"
    ADJUSTMENT = "adjustment"
    SALE = "sale"
    RETURN = "return"


class Category(TenantScoped, table=True):
    """Product category for catalog and POS grouping."""

    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_categories_tenant_name"),
    )

    name: str = Field(index=True)
    description: str | None = None
    image_url: str | None = None
    blurhash: str | None = None
    thumbnail: str | None = None

    products: list["Product"] = Relationship(back_populates="category")

    def __repr__(self) -> str:
        return f"<Category(id={self.id}, name={self.name})>"

class Product(TenantScoped, table=True):
    """Unified product catalog item shared by e-commerce and POS."""

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sku", name="uq_products_tenant_sku"),
        UniqueConstraint("tenant_id", "barcode", name="uq_products_tenant_barcode"),
    )

    sku: str = Field(index=True)
    barcode: str | None = Field(default=None, index=True)
    name: str = Field(index=True)
    description: str | None = None
    quantity: int = Field(default=0)
    reorder_level: int = Field(default=0)
    cost_price: Decimal = Field(max_digits=10, decimal_places=2)
    selling_price: Decimal = Field(max_digits=10, decimal_places=2)
    image_url: str | None = None
    blurhash: str | None = None
    thumbnail: str | None = None
    is_active: bool = Field(default=True)
    category_id: uuid.UUID = Field(foreign_key="categories.id")

    category: Category = Relationship(back_populates="products")
    transactions: list["InventoryTransaction"] = Relationship(
        back_populates="product",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    audit_records: list["AuditStock"] = Relationship(
        back_populates="product",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


    def __repr__(self) -> str:
        return f"<Product(id={self.id}, sku={self.sku}, name={self.name}, quantity={self.quantity})>"


class InventoryTransaction(TenantScoped, table=True):
    """Immutable ledger of stock movements (sales, restocks, adjustments)."""

    __tablename__ = "inventory_transactions"

    product_id: uuid.UUID = Field(foreign_key="products.id")
    quantity: int
    transaction_type: TransactionType
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    product: Product = Relationship(back_populates="transactions")

    def __repr__(self) -> str:
        return f"<InventoryTransaction(id={self.id}, product_id={self.product_id}, quantity={self.quantity}, transaction_type={self.transaction_type})>"


class AuditStock(TenantScoped, table=True):
    """Physical stocktake / audit record for a product."""

    __tablename__ = "audit_stock"

    product_id: uuid.UUID = Field(foreign_key="products.id")
    audited_quantity: int
    audit_date: date = Field(default_factory=lambda: datetime.now(timezone.utc).date())

    product: Product = Relationship(back_populates="audit_records")

    def __repr__(self) -> str:
        return f"<AuditStock(id={self.id}, product_id={self.product_id}, audited_quantity={self.audited_quantity}, audit_date={self.audit_date})>"
