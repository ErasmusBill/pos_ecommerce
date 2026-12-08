import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from cart.models import CartStatus
from sales.models import PaymentMethod, SaleChannel
from sales.schema import DeliveryCreate


class CartItemAdd(BaseModel):
    """Payload to add a product to the cart (or increment its quantity)."""

    product_id: uuid.UUID
    quantity: int = Field(default=1, gt=0)


class CartItemUpdate(BaseModel):
    """Payload to set a cart item's quantity (0 removes the item)."""

    quantity: int = Field(ge=0)


class CartItemRead(BaseModel):
    """Cart line item enriched with live product details."""

    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    name: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    image_url: str | None = None
    thumbnail: str | None = None
    blurhash: str | None = None


class CartRead(BaseModel):
    """Full cart representation with computed item_count and subtotal."""

    id: uuid.UUID
    user_id: uuid.UUID | None
    session_id: str | None
    channel: SaleChannel
    status: CartStatus
    discount_code: str | None
    item_count: int
    subtotal: Decimal
    created_at: datetime
    updated_at: datetime
    items: list[CartItemRead] = Field(default_factory=list)


class CartCheckoutRequest(BaseModel):
    """Checkout payload to convert the active cart into a Sale."""

    payment_method: PaymentMethod = PaymentMethod.CASH
    amount_paid: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    discount_code: str | None = None
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    cashier_id: uuid.UUID | None = None
    notes: str | None = None
    tag_ids: list[uuid.UUID] = Field(default_factory=list)
    delivery: DeliveryCreate | None = None
