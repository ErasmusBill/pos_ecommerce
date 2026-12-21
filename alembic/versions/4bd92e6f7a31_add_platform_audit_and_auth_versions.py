"""add platform audit log and user auth versions

Revision ID: 4bd92e6f7a31
Revises: 31e7c4a9b2d6
Create Date: 2026-12-18 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "4bd92e6f7a31"
down_revision: Union[str, Sequence[str], None] = "31e7c4a9b2d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    if "auth_version" not in user_columns:
        op.add_column(
            "users",
            sa.Column("auth_version", sa.Integer(), nullable=False, server_default="0"),
        )
    if not inspector.has_table("platform_audit_logs"):
        op.create_table(
            "platform_audit_logs",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor_id", sa.Uuid(), nullable=True),
            sa.Column("actor_display_name", sa.String(), nullable=True),
            sa.Column("actor_email", sa.String(), nullable=True),
            sa.Column("action", sa.String(length=120), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("tenant_name", sa.String(), nullable=True),
            sa.Column("target_type", sa.String(length=80), nullable=False),
            sa.Column("target_id", sa.String(length=100), nullable=True),
            sa.Column("outcome", sa.String(length=24), nullable=False, server_default="success"),
            sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_platform_audit_logs_actor_id", "platform_audit_logs", ["actor_id"])
        op.create_index("ix_platform_audit_logs_tenant_id", "platform_audit_logs", ["tenant_id"])
        op.create_index("ix_platform_audit_logs_action", "platform_audit_logs", ["action"])
        op.create_index("ix_platform_audit_logs_outcome", "platform_audit_logs", ["outcome"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("platform_audit_logs"):
        op.drop_table("platform_audit_logs")
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    if "auth_version" in user_columns:
        op.drop_column("users", "auth_version")
