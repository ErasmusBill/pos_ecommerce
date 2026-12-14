import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    AnyHttpUrl,
    SecretStr,
    field_validator,
)

from payments.models import PaymentProvider, PaymentStatus


class PaymentInitiateRequest(BaseModel):
    """Payload to initiate an idempotent online payment for a pending Sale."""

    sale_id: uuid.UUID
    provider: PaymentProvider
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    customer_email: EmailStr | None = None
    idempotency_key: str | None = None


PaystackCurrency = Literal["GHS", "NGN", "ZAR", "USD"]


class TenantPaystackSettingsUpdate(BaseModel):
    secret_key: SecretStr = Field(
        description="Paystack secret key. It is encrypted before storage and never returned."
    )
    currency: PaystackCurrency = "GHS"
    callback_url: AnyHttpUrl | None = Field(
        default=None,
        description="Tenant storefront URL where Paystack returns the customer with the payment reference.",
    )

    @field_validator("currency", mode="before")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.upper() if isinstance(value, str) else value

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("sk_test_", "sk_live_")):
            raise ValueError("A Paystack test or live secret key is required")
        return value


class TenantPaystackSettingsRead(BaseModel):
    configured: bool
    currency: PaystackCurrency | None = None
    callback_url: AnyHttpUrl | None = None
    is_active: bool = False


class PaymentVerifyRequest(BaseModel):
    reference: str = Field(min_length=8, max_length=100)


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
    authorization_url: str | None = None
    access_code: str | None = None
    paid_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PaymentTransactionEnvelope(BaseModel):
    message: str
    data: PaymentTransactionRead
