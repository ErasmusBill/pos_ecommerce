import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from inventory.schema import CategoryRead


def _normalize_service_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Service name must not be blank")
    return cleaned


class ServiceBase(BaseModel):
    """Shared fields for Service schemas."""

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    duration_minutes: int | None = Field(default=None, gt=0)
    is_active: bool = True
    category_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _normalize_service_name(value)

    @field_validator("description", mode="before")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ServiceCreate(ServiceBase):
    """Schema for creating a new service."""


class ServiceUpdate(BaseModel):
    """Schema for partially updating a service."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    duration_minutes: int | None = Field(default=None, gt=0)
    is_active: bool | None = None
    category_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_service_name(value)

    @field_validator("description", mode="before")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_patch(self) -> "ServiceUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one service field must be provided")
        nullable_fields = {"description", "duration_minutes", "category_id"}
        if any(
            getattr(self, field) is None
            for field in self.model_fields_set
            if field not in nullable_fields
        ):
            raise ValueError("Non-nullable service fields cannot be set to null")
        return self


class ServiceRead(BaseModel):
    """Schema for returning a service."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    description: str | None = None
    price: Decimal
    duration_minutes: int | None = None
    is_active: bool
    category_id: uuid.UUID | None = None
    category: CategoryRead | None = None
    created_at: datetime
    updated_at: datetime
