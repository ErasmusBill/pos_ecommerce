import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, field_validator


class NewsletterSubscribeRequest(BaseModel):
    """Public payload to subscribe an email to a tenant's newsletter."""

    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value


class NewsletterSubscribeData(BaseModel):
    """Minimal subscription confirmation data."""

    email: EmailStr
    tenant_id: uuid.UUID


class NewsletterSubscriberRead(BaseModel):
    """Full subscriber record for tenant staff/owners."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    email: EmailStr
    is_active: bool
    created_at: datetime
    updated_at: datetime
