"""enforce single active owner per tenant

Revision ID: a1b2c3d4e5f6
Revises: 9c2e4b7a1f10
Create Date: 2026-12-22 14:20:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "9c2e4b7a1f10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    indexes = {
        idx["name"]
        for idx in sa.inspect(bind).get_indexes("tenant_memberships")
    }
    if "uq_tenant_single_active_owner" not in indexes:
        if bind.dialect.name == "postgresql":
            op.create_index(
                "uq_tenant_single_active_owner",
                "tenant_memberships",
                ["tenant_id"],
                unique=True,
                postgresql_where=sa.text("role = 'OWNER' AND is_active IS TRUE"),
            )
        else:
            op.create_index(
                "uq_tenant_single_active_owner",
                "tenant_memberships",
                ["tenant_id"],
                unique=True,
                sqlite_where=sa.text("role = 'OWNER' AND is_active = 1"),
            )


def downgrade() -> None:
    bind = op.get_bind()
    indexes = {
        idx["name"]
        for idx in sa.inspect(bind).get_indexes("tenant_memberships")
    }
    if "uq_tenant_single_active_owner" in indexes:
        op.drop_index("uq_tenant_single_active_owner", table_name="tenant_memberships")
