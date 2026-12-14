"""add tenant-specific Paystack callback URL

Revision ID: d082fb1b4e76
Revises: 7a4d6c1e93f0
Create Date: 2026-12-16 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d082fb1b4e76"
down_revision: Union[str, Sequence[str], None] = "7a4d6c1e93f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenant_paystack_settings")
    }
    if "callback_url" not in columns:
        op.add_column(
            "tenant_paystack_settings",
            sa.Column("callback_url", sa.String(), nullable=True),
        )


def downgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenant_paystack_settings")
    }
    if "callback_url" in columns:
        op.drop_column("tenant_paystack_settings", "callback_url")
