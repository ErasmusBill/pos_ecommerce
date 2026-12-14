import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum

from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from common.models import TenantScoped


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


class PaymentTransaction(TenantScoped, table=True):
    """Idempotent payment record linked to a Sale."""

    __tablename__ = "payment_transactions"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_payments_reference_global"),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_payments_tenant_idempotency_key",
        ),
    )

    sale_id: uuid.UUID = Field(foreign_key="sales.id", index=True)
    provider: PaymentProvider
    reference: str
    idempotency_key: str = Field(index=True)
    amount: Decimal = Field(max_digits=12, decimal_places=2)
    currency: str = Field(default="USD")
    status: PaymentStatus = Field(default=PaymentStatus.PENDING)
    authorization_url: str | None = None
    access_code: str | None = None
    paid_at: datetime | None = None
    raw_event: str | None = None

    def __repr__(self) -> str:
        return f"<PaymentTransaction(id={self.id}, sale_id={self.sale_id}, provider={self.provider}, reference={self.reference}, status={self.status})>"


class TenantPaystackSettings(TenantScoped, table=True):
    __tablename__ = "tenant_paystack_settings"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_tenant_paystack_settings"),
    )

    secret_key_ciphertext: str
    currency: str = Field(default="GHS", max_length=3)
    callback_url: str | None = None
    is_active: bool = Field(default=True)