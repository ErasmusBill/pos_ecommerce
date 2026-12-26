import uuid
from decimal import Decimal
from typing import Optional

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, Relationship

from common.models import TenantScoped
from inventory.models import Category


class Service(TenantScoped, table=True):
    """Tenant-scoped service offering (e.g. consultations, repairs, bookings)."""

    __tablename__ = "services"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_services_tenant_name"),
    )

    name: str = Field(index=True, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    price: Decimal = Field(max_digits=10, decimal_places=2)
    duration_minutes: int | None = Field(default=None)
    is_active: bool = Field(default=True, index=True)
    category_id: uuid.UUID | None = Field(
        default=None, foreign_key="categories.id", index=True
    )

    category: Optional[Category] = Relationship()

    def __repr__(self) -> str:
        return f"<Service(id={self.id}, name={self.name}, price={self.price})>"
