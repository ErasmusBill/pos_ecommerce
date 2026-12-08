import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum

from sqlmodel import Field

from common.models import BaseDBModel


class PaymentProvider(str, Enum):
    """Supported online and manual payment providers."""

    PAYSTACK = "paystack"
    STRIPE = "stripe"
    MANUAL = "manual"


class PaymentStatus(str, Enum):
    """Lifecycle status of a payment transaction."""

    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    REFUNDED = "refunded"


class PaymentTransaction(BaseDBModel, table=True):
    """Idempotent payment record linked to a Sale."""

    __tablename__ = "payment_transactions"

    sale_id: uuid.UUID = Field(foreign_key="sales.id", index=True)
    provider: PaymentProvider
    reference: str = Field(index=True, unique=True)
    idempotency_key: str = Field(index=True, unique=True)
    amount: Decimal = Field(max_digits=12, decimal_places=2)
    currency: str = Field(default="USD")
    status: PaymentStatus = Field(default=PaymentStatus.PENDING)
    paid_at: datetime | None = None
    raw_event: str | None = None

    def __repr__(self) -> str:
        return f"<PaymentTransaction(id={self.id}, sale_id={self.sale_id}, provider={self.provider}, reference={self.reference}, status={self.status})>"