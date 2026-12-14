"""add tenant isolation and backfill existing records

Revision ID: f5b72a6c819d
Revises: c13e5f7a2d9b
Create Date: 2026-12-15 00:00:00.000000
"""

from datetime import datetime, timezone
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f5b72a6c819d"
down_revision: Union[str, Sequence[str], None] = "c13e5f7a2d9b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
TENANT_TABLES = (
    "categories",
    "products",
    "inventory_transactions",
    "audit_stock",
    "carts",
    "cart_items",
    "discounts",
    "discount_usages",
    "discount_product_links",
    "discount_category_links",
    "sales",
    "sale_items",
    "sale_tags",
    "sale_tag_links",
    "pos_shifts",
    "delivery_trackings",
    "payment_transactions",
    "notifications",
)


def _inspector():
    return sa.inspect(op.get_bind())


def _create_tenant_tables() -> None:
    inspector = _inspector()
    if not inspector.has_table("tenants"):
        op.create_table(
            "tenants",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("slug", sa.String(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_tenants_slug", "tenants", ["slug"], unique=True)

    inspector = _inspector()
    if not inspector.has_table("tenant_memberships"):
        op.create_table(
            "tenant_memberships",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column(
                "role",
                sa.Enum("OWNER", "ADMIN", "STAFF", "CUSTOMER", name="tenantmemberrole"),
                nullable=False,
            ),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_tenant_membership"),
        )
        op.create_index(
            "ix_tenant_memberships_tenant_id",
            "tenant_memberships",
            ["tenant_id"],
        )
        op.create_index(
            "ix_tenant_memberships_user_id",
            "tenant_memberships",
            ["user_id"],
        )

    op.execute(
        sa.text(
            """
            INSERT INTO tenants (id, created_at, updated_at, name, slug, is_active)
            SELECT :tenant_id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                   'Default Tenant', 'default', TRUE
            WHERE NOT EXISTS (SELECT 1 FROM tenants WHERE id = :tenant_id)
            """
        ).bindparams(tenant_id=DEFAULT_TENANT_ID)
    )


def _create_notifications_table_if_missing() -> None:
    if _inspector().has_table("notifications"):
        return
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column(
            "notification_type",
            sa.Enum(
                "ORDER_CONFIRMATION",
                "PAYMENT_RECEIVED",
                "DELIVERY_UPDATE",
                "LOW_STOCK_ALERT",
                "SYSTEM",
                name="notificationtype",
            ),
            nullable=False,
        ),
        sa.Column(
            "channel",
            sa.Enum("IN_APP", "EMAIL", "BOTH", name="notificationchannel"),
            nullable=False,
        ),
        sa.Column("is_read", sa.Boolean(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reference_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])
    op.create_index("ix_notifications_is_read", "notifications", ["is_read"])
    op.create_index(
        "ix_notifications_reference_id", "notifications", ["reference_id"]
    )


def _add_tenant_columns_and_backfill() -> None:
    bind = op.get_bind()
    for table in TENANT_TABLES:
        inspector = _inspector()
        if not inspector.has_table(table):
            continue
        columns = {column["name"] for column in inspector.get_columns(table)}
        if "tenant_id" not in columns:
            op.add_column(
                table,
                sa.Column(
                    "tenant_id",
                    sa.Uuid(),
                    sa.ForeignKey(
                        "tenants.id",
                        name=f"fk_{table}_tenant_id_tenants",
                    ),
                    nullable=True,
                ),
            )
        bind.execute(
            sa.text(f'UPDATE "{table}" SET tenant_id = :tenant_id WHERE tenant_id IS NULL'),
            {"tenant_id": DEFAULT_TENANT_ID},
        )
        op.alter_column(table, "tenant_id", nullable=False)
        if f"ix_{table}_tenant_id" not in {
            index["name"] for index in _inspector().get_indexes(table)
        }:
            op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def _backfill_memberships() -> None:
    bind = op.get_bind()
    users = bind.execute(
        sa.text("SELECT id, is_superuser FROM users")
    ).fetchall()
    existing = {
        row[0]
        for row in bind.execute(
            sa.text(
                "SELECT user_id FROM tenant_memberships WHERE tenant_id = :tenant_id"
            ),
            {"tenant_id": DEFAULT_TENANT_ID},
        ).fetchall()
    }
    now = datetime.now(timezone.utc)
    membership_table = sa.table(
        "tenant_memberships",
        sa.column("id", sa.Uuid()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        sa.column("tenant_id", sa.Uuid()),
        sa.column("user_id", sa.Uuid()),
        sa.column(
            "role",
            sa.Enum("OWNER", "ADMIN", "STAFF", "CUSTOMER", name="tenantmemberrole"),
        ),
        sa.column("is_active", sa.Boolean()),
    )
    for user_id, is_superuser in users:
        if user_id in existing:
            continue
        bind.execute(
            membership_table.insert().values(
                id=uuid.uuid4(),
                created_at=now,
                updated_at=now,
                tenant_id=DEFAULT_TENANT_ID,
                user_id=user_id,
                role="OWNER" if is_superuser else "STAFF",
                is_active=True,
            )
        )


def _replace_global_unique_indexes() -> None:
    inspector = _inspector()
    global_unique_indexes = (
        ("categories", "ix_categories_name", "name"),
        ("products", "ix_products_sku", "sku"),
        ("products", "ix_products_barcode", "barcode"),
        ("discounts", "ix_discounts_code", "code"),
        ("sales", "ix_sales_receipt_number", "receipt_number"),
        ("sale_tags", "ix_sale_tags_name", "name"),
        (
            "delivery_trackings",
            "ix_delivery_trackings_tracking_number",
            "tracking_number",
        ),
        (
            "payment_transactions",
            "ix_payment_transactions_reference",
            "reference",
        ),
        (
            "payment_transactions",
            "ix_payment_transactions_idempotency_key",
            "idempotency_key",
        ),
    )
    for table, index_name, column in global_unique_indexes:
        if not inspector.has_table(table):
            continue
        indexes = {index["name"]: index for index in _inspector().get_indexes(table)}
        if index_name in indexes and indexes[index_name]["unique"]:
            op.drop_index(index_name, table_name=table)
        if index_name not in {
            index["name"] for index in _inspector().get_indexes(table)
        }:
            op.create_index(index_name, table, [column], unique=False)

    constraints = (
        ("cart_items", "uq_cart_product", ("tenant_id", "cart_id", "product_id")),
    )
    unique_constraints = {
        table: {item["name"] for item in _inspector().get_unique_constraints(table)}
        for table, _, _ in constraints
        if _inspector().has_table(table)
    }
    for table, name, columns in constraints:
        if not _inspector().has_table(table):
            continue
        if name in unique_constraints.get(table, set()):
            op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(name, table, list(columns))

    tenant_unique_constraints = (
        ("categories", "uq_categories_tenant_name", ("tenant_id", "name")),
        ("products", "uq_products_tenant_sku", ("tenant_id", "sku")),
        ("products", "uq_products_tenant_barcode", ("tenant_id", "barcode")),
        ("discounts", "uq_discounts_tenant_code", ("tenant_id", "code")),
        ("sales", "uq_sales_tenant_receipt_number", ("tenant_id", "receipt_number")),
        ("sale_tags", "uq_sale_tags_tenant_name", ("tenant_id", "name")),
        (
            "delivery_trackings",
            "uq_delivery_tenant_tracking_number",
            ("tenant_id", "tracking_number"),
        ),
        (
            "payment_transactions",
            "uq_payments_tenant_reference",
            ("tenant_id", "reference"),
        ),
        (
            "payment_transactions",
            "uq_payments_tenant_idempotency_key",
            ("tenant_id", "idempotency_key"),
        ),
    )
    for table, name, columns in tenant_unique_constraints:
        if not _inspector().has_table(table):
            continue
        current = {
            item["name"] for item in _inspector().get_unique_constraints(table)
        }
        if name not in current:
            op.create_unique_constraint(name, table, list(columns))


def upgrade() -> None:
    _create_tenant_tables()
    _create_notifications_table_if_missing()
    _add_tenant_columns_and_backfill()
    _backfill_memberships()
    _replace_global_unique_indexes()


def downgrade() -> None:
    bind = op.get_bind()
    tenant_count = bind.execute(sa.text("SELECT COUNT(*) FROM tenants")).scalar_one()
    if tenant_count > 1:
        raise RuntimeError(
            "Cannot downgrade multi-tenant data: tenant records would be merged."
        )

    for table, name in (
        ("categories", "uq_categories_tenant_name"),
        ("products", "uq_products_tenant_sku"),
        ("products", "uq_products_tenant_barcode"),
        ("discounts", "uq_discounts_tenant_code"),
        ("sales", "uq_sales_tenant_receipt_number"),
        ("sale_tags", "uq_sale_tags_tenant_name"),
        ("delivery_trackings", "uq_delivery_tenant_tracking_number"),
        ("payment_transactions", "uq_payments_tenant_reference"),
        ("payment_transactions", "uq_payments_tenant_idempotency_key"),
        ("cart_items", "uq_cart_product"),
    ):
        if _inspector().has_table(table):
            constraints = {
                item["name"] for item in _inspector().get_unique_constraints(table)
            }
            if name in constraints:
                op.drop_constraint(name, table, type_="unique")

    for table, index_name, column in (
        ("categories", "ix_categories_name", "name"),
        ("products", "ix_products_sku", "sku"),
        ("products", "ix_products_barcode", "barcode"),
        ("discounts", "ix_discounts_code", "code"),
        ("sales", "ix_sales_receipt_number", "receipt_number"),
        ("sale_tags", "ix_sale_tags_name", "name"),
        (
            "delivery_trackings",
            "ix_delivery_trackings_tracking_number",
            "tracking_number",
        ),
        (
            "payment_transactions",
            "ix_payment_transactions_reference",
            "reference",
        ),
        (
            "payment_transactions",
            "ix_payment_transactions_idempotency_key",
            "idempotency_key",
        ),
    ):
        if _inspector().has_table(table):
            op.drop_index(index_name, table_name=table)
            op.create_index(index_name, table, [column], unique=True)

    for table in TENANT_TABLES:
        if not _inspector().has_table(table):
            continue
        if "tenant_id" in {
            column["name"] for column in _inspector().get_columns(table)
        }:
            op.drop_index(f"ix_{table}_tenant_id", table_name=table)
            op.drop_column(table, "tenant_id")

    if _inspector().has_table("tenant_memberships"):
        op.drop_table("tenant_memberships")
    if _inspector().has_table("tenants"):
        op.drop_table("tenants")
