import uuid
from enum import Enum

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Relationship

from common.models import TenantScoped
from inventory.models import Product
from sales.models import SaleChannel


class CartStatus(str, Enum):
    """Lifecycle status of a shopping cart."""

    ACTIVE = "active"
    CONVERTED = "converted"
    ABANDONED = "abandoned"


class Cart(TenantScoped, table=True):
    """Persistent shopping cart for logged-in users, guest sessions, or held POS orders."""

    __tablename__ = "carts"

    user_id: uuid.UUID | None = Field(default=None, foreign_key="users.id", index=True)
    session_id: str | None = Field(default=None, index=True)
    channel: SaleChannel = Field(default=SaleChannel.ECOMMERCE)
    status: CartStatus = Field(default=CartStatus.ACTIVE)
    discount_code: str | None = None

    items: list["CartItem"] = Relationship(
        back_populates="cart",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )

    def __repr__(self) -> str:
        return f"<Cart(id={self.id}, user_id={self.user_id}, session_id={self.session_id}, status={self.status})>"


class CartItem(TenantScoped, table=True):
    """Line item inside a Cart referencing a live Product."""

    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "cart_id",
            "product_id",
            name="uq_cart_product",
        ),
    )

    cart_id: uuid.UUID = Field(foreign_key="carts.id")
    product_id: uuid.UUID = Field(foreign_key="products.id")
    quantity: int = Field(default=1)

    cart: Cart = Relationship(back_populates="items")
    product: Product = Relationship()


    def __repr__(self) -> str:
        return f"<CartItem(cart_id={self.cart_id}, product_id={self.product_id}, quantity={self.quantity})>"
