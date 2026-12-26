"""add services table

Revision ID: c7d9e1f3a5b2
Revises: a1b2c3d4e5f6
Create Date: 2026-12-26 10:12:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c7d9e1f3a5b2"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "services" not in inspector.get_table_names():
        op.create_table(
            "services",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("description", sa.String(length=2000), nullable=True),
            sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
            sa.Column("duration_minutes", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "name", name="uq_services_tenant_name"),
        )
        op.create_index("ix_services_tenant_id", "services", ["tenant_id"], unique=False)
        op.create_index("ix_services_name", "services", ["name"], unique=False)
        op.create_index("ix_services_is_active", "services", ["is_active"], unique=False)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "services" in inspector.get_table_names():
        op.drop_index("ix_services_is_active", table_name="services")
        op.drop_index("ix_services_name", table_name="services")
        op.drop_index("ix_services_tenant_id", table_name="services")
        op.drop_table("services")
