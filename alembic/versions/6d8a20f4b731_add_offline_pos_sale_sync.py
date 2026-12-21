"""add idempotent offline POS sale sync

Revision ID: 6d8a20f4b731
Revises: 4bd92e6f7a31
Create Date: 2026-12-18 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "6d8a20f4b731"
down_revision: Union[str, Sequence[str], None] = "4bd92e6f7a31"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("sales")}
    columns = (
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("idempotency_payload_hash", sa.String(length=64), nullable=True),
        sa.Column("offline_sync", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("client_created_at", sa.DateTime(timezone=True), nullable=True),
    )
    for column in columns:
        if column.name not in existing:
            op.add_column("sales", column)
    constraints = {constraint["name"] for constraint in sa.inspect(op.get_bind()).get_unique_constraints("sales")}
    if "uq_sales_tenant_idempotency_key" not in constraints:
        with op.batch_alter_table("sales") as batch_op:
            batch_op.create_unique_constraint(
                "uq_sales_tenant_idempotency_key", ["tenant_id", "idempotency_key"]
            )


def downgrade() -> None:
    constraints = {constraint["name"] for constraint in sa.inspect(op.get_bind()).get_unique_constraints("sales")}
    if "uq_sales_tenant_idempotency_key" in constraints:
        with op.batch_alter_table("sales") as batch_op:
            batch_op.drop_constraint("uq_sales_tenant_idempotency_key", type_="unique")
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("sales")}
    for name in ("client_created_at", "offline_sync", "idempotency_payload_hash", "idempotency_key"):
        if name in existing:
            op.drop_column("sales", name)
