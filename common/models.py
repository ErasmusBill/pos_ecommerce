import uuid
from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


class BaseDBModel(SQLModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column_kwargs={"onupdate": lambda: datetime.now(timezone.utc)},
    )


class TenantScoped(BaseDBModel):
    __tenant_scoped__ = True

    tenant_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="tenants.id",
        index=True,
        nullable=False,
    )