import uuid
from enum import Enum

from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from common.models import BaseDBModel


class TenantMemberRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    STAFF = "staff"
    CUSTOMER = "customer"


class Tenant(BaseDBModel, table=True):
    __tablename__ = "tenants"

    name: str
    slug: str = Field(index=True, unique=True)
    is_active: bool = Field(default=True)


class TenantMembership(BaseDBModel, table=True):
    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_tenant_membership"),
    )

    tenant_id: uuid.UUID = Field(foreign_key="tenants.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    role: TenantMemberRole = Field(default=TenantMemberRole.STAFF)
    is_active: bool = Field(default=True)
