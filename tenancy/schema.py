import uuid
from datetime import datetime
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tenancy.models import TenantMemberRole


def _normalize_tenant_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Name must not be blank")
    return normalized


def _normalize_tenant_slug(value: str) -> str:
    normalized = value.strip().lower()
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalized) is None:
        raise ValueError("Slug must contain lowercase letters, numbers, and hyphens only")
    return normalized


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=80)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _normalize_tenant_name(value)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        return _normalize_tenant_slug(value)


class TenantUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=80)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _normalize_tenant_name(value)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _normalize_tenant_slug(value)

    @model_validator(mode="after")
    def validate_patch(self) -> "TenantUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one tenant field must be provided")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Tenant fields cannot be set to null")
        return self


class TenantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class TenantStorefrontRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str


class TenantMembershipCreate(BaseModel):
    user_id: uuid.UUID
    role: TenantMemberRole = TenantMemberRole.STAFF


class TenantMembershipUpdate(BaseModel):
    role: TenantMemberRole | None = None
    is_active: bool | None = None


class TenantMembershipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tenant_id: uuid.UUID
    user_id: uuid.UUID
    role: TenantMemberRole
    is_active: bool
    created_at: datetime
