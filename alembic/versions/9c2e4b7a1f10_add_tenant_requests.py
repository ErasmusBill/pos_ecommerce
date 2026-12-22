"""add tenant_requests table for shop onboarding

Revision ID: 9c2e4b7a1f10
Revises: 6d8a20f4b731
Create Date: 2026-12-22 13:35:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9c2e4b7a1f10"
down_revision: Union[str, Sequence[str], None] = "6d8a20f4b731"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "tenant_requests" not in inspector.get_table_names():
        op.create_table(
            "tenant_requests",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("user_name", sa.String(length=255), nullable=False),
            sa.Column("user_email", sa.String(length=255), nullable=False),
            sa.Column("shop_name", sa.String(length=120), nullable=False),
            sa.Column("requested_slug", sa.String(length=80), nullable=False),
            sa.Column("message", sa.String(length=1000), nullable=True),
            sa.Column(
                "status",
                sa.Enum("PENDING", "APPROVED", "REJECTED", name="tenantrequeststatus"),
                nullable=False,
            ),
            sa.Column("admin_note", sa.String(length=1000), nullable=True),
            sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_tenant_requests_user_id", "tenant_requests", ["user_id"], unique=False)
        op.create_index("ix_tenant_requests_requested_slug", "tenant_requests", ["requested_slug"], unique=False)
        op.create_index("ix_tenant_requests_status", "tenant_requests", ["status"], unique=False)
        op.create_index("ix_tenant_requests_tenant_id", "tenant_requests", ["tenant_id"], unique=False)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "tenant_requests" in inspector.get_table_names():
        op.drop_index("ix_tenant_requests_tenant_id", table_name="tenant_requests")
        op.drop_index("ix_tenant_requests_status", table_name="tenant_requests")
        op.drop_index("ix_tenant_requests_requested_slug", table_name="tenant_requests")
        op.drop_index("ix_tenant_requests_user_id", table_name="tenant_requests")
        op.drop_table("tenant_requests")
        if op.get_bind().dialect.name == "postgresql":
            sa.Enum(name="tenantrequeststatus").drop(op.get_bind(), checkfirst=True)
