"""add tenant-specific Paystack credentials and checkout data

Revision ID: 7a4d6c1e93f0
Revises: f5b72a6c819d
Create Date: 2026-12-14 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7a4d6c1e93f0"
down_revision: Union[str, Sequence[str], None] = "f5b72a6c819d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _inspector():
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    if not _inspector().has_table("tenant_paystack_settings"):
        op.create_table(
            "tenant_paystack_settings",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("secret_key_ciphertext", sa.String(), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", name="uq_tenant_paystack_settings"),
        )
        op.create_index(
            "ix_tenant_paystack_settings_tenant_id",
            "tenant_paystack_settings",
            ["tenant_id"],
        )

    transaction_columns = {
        column["name"]
        for column in _inspector().get_columns("payment_transactions")
    }
    if "authorization_url" not in transaction_columns:
        op.add_column(
            "payment_transactions",
            sa.Column("authorization_url", sa.String(), nullable=True),
        )
    if "access_code" not in transaction_columns:
        op.add_column(
            "payment_transactions",
            sa.Column("access_code", sa.String(), nullable=True),
        )

    duplicates = op.get_bind().execute(
        sa.text(
            """
            SELECT reference
            FROM payment_transactions
            GROUP BY reference
            HAVING COUNT(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicates is not None:
        raise RuntimeError(
            "Payment references must be globally unique before enabling "
            "tenant-specific Paystack webhooks."
        )

    constraints = {
        item["name"]
        for item in _inspector().get_unique_constraints("payment_transactions")
    }
    if "uq_payments_tenant_reference" in constraints:
        op.drop_constraint(
            "uq_payments_tenant_reference",
            "payment_transactions",
            type_="unique",
        )

    indexes = {
        item["name"]: item
        for item in _inspector().get_indexes("payment_transactions")
    }
    if "ix_payment_transactions_reference" in indexes:
        op.drop_index(
            "ix_payment_transactions_reference",
            table_name="payment_transactions",
        )

    constraints = {
        item["name"]
        for item in _inspector().get_unique_constraints("payment_transactions")
    }
    if "uq_payments_reference_global" not in constraints:
        op.create_unique_constraint(
            "uq_payments_reference_global",
            "payment_transactions",
            ["reference"],
        )


def downgrade() -> None:
    constraints = {
        item["name"]
        for item in _inspector().get_unique_constraints("payment_transactions")
    }
    if "uq_payments_reference_global" in constraints:
        op.drop_constraint(
            "uq_payments_reference_global",
            "payment_transactions",
            type_="unique",
        )
    constraints = {
        item["name"]
        for item in _inspector().get_unique_constraints("payment_transactions")
    }
    if "uq_payments_tenant_reference" not in constraints:
        op.create_unique_constraint(
            "uq_payments_tenant_reference",
            "payment_transactions",
            ["tenant_id", "reference"],
        )
    indexes = {
        item["name"] for item in _inspector().get_indexes("payment_transactions")
    }
    if "ix_payment_transactions_reference" not in indexes:
        op.create_index(
            "ix_payment_transactions_reference",
            "payment_transactions",
            ["reference"],
        )

    columns = {
        column["name"]
        for column in _inspector().get_columns("payment_transactions")
    }
    if "access_code" in columns:
        op.drop_column("payment_transactions", "access_code")
    if "authorization_url" in columns:
        op.drop_column("payment_transactions", "authorization_url")

    if _inspector().has_table("tenant_paystack_settings"):
        op.drop_table("tenant_paystack_settings")
