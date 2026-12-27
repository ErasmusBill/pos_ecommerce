"""add storefront_layout and newsletter_subscribers

Revision ID: e8f1a2b3c4d5
Revises: d2e4f6a8b0c1
Create Date: 2026-12-27 16:20:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8f1a2b3c4d5"
down_revision: Union[str, Sequence[str], None] = "d2e4f6a8b0c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    tenant_cols = {col["name"] for col in inspector.get_columns("tenants")}
    if "storefront_layout" not in tenant_cols:
        op.add_column(
            "tenants",
            sa.Column(
                "storefront_layout",
                sa.String(length=24),
                nullable=False,
                server_default="editorial",
            ),
        )

    if "newsletter_subscribers" not in inspector.get_table_names():
        op.create_table(
            "newsletter_subscribers",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "email", name="uq_newsletter_tenant_email"),
        )
        op.create_index(
            "ix_newsletter_subscribers_tenant_id",
            "newsletter_subscribers",
            ["tenant_id"],
            unique=False,
        )
        op.create_index(
            "ix_newsletter_subscribers_email",
            "newsletter_subscribers",
            ["email"],
            unique=False,
        )
        op.create_index(
            "ix_newsletter_subscribers_is_active",
            "newsletter_subscribers",
            ["is_active"],
            unique=False,
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if "newsletter_subscribers" in inspector.get_table_names():
        op.drop_index("ix_newsletter_subscribers_is_active", table_name="newsletter_subscribers")
        op.drop_index("ix_newsletter_subscribers_email", table_name="newsletter_subscribers")
        op.drop_index("ix_newsletter_subscribers_tenant_id", table_name="newsletter_subscribers")
        op.drop_table("newsletter_subscribers")

    tenant_cols = {col["name"] for col in inspector.get_columns("tenants")}
    if "storefront_layout" in tenant_cols:
        op.drop_column("tenants", "storefront_layout")
