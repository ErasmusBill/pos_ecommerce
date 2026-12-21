import uuid
from typing import Any

from sqlalchemy import Column, ForeignKey, JSON, Uuid
from sqlmodel import Field

from common.models import BaseDBModel


class PlatformAuditLog(BaseDBModel, table=True):
    __tablename__ = "platform_audit_logs"

    actor_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    actor_display_name: str | None = None
    actor_email: str | None = None
    action: str = Field(index=True, max_length=120)
    tenant_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(Uuid, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    tenant_name: str | None = None
    target_type: str = Field(max_length=80)
    target_id: str | None = Field(default=None, max_length=100)
    outcome: str = Field(default="success", max_length=24, index=True)
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
