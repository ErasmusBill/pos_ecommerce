import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from payments.models import PaymentProvider, PaymentStatus


class PaymentInitiateRequest(BaseModel):
    """Payload to initiate an idempotent online payment for a pending Sale."""

    sale_id: uuid.UUID
    provider: PaymentProvider
    currency: str = Field(default="USD", min_length=3, max_length=5)
    idempotency_key: str | None = None


class PaymentTransactionRead(BaseModel):
    """Schema for returning a payment transaction."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sale_id: uuid.UUID
    provider: PaymentProvider
    reference: str
    idempotency_key: str
    amount: Decimal
    currency: str
    status: PaymentStatus
    paid_at: datetime | None
    created_at: datetime
    updated_at: datetime
