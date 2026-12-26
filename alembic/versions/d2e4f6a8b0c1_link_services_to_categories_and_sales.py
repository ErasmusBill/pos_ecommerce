"""link services to categories and sale_items

Revision ID: d2e4f6a8b0c1
Revises: c7d9e1f3a5b2
Create Date: 2026-12-26 10:20:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d2e4f6a8b0c1"
down_revision: Union[str, Sequence[str], None] = "c7d9e1f3a5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    service_cols = {col["name"] for col in inspector.get_columns("services")}
    if "category_id" not in service_cols:
        with op.batch_alter_table("services") as batch_op:
            batch_op.add_column(sa.Column("category_id", sa.Uuid(), nullable=True))
            batch_op.create_foreign_key(
                "fk_services_category_id_categories",
                "categories",
                ["category_id"],
                ["id"],
            )
            batch_op.create_index("ix_services_category_id", ["category_id"], unique=False)

    sale_item_cols = {col["name"] for col in inspector.get_columns("sale_items")}
    with op.batch_alter_table("sale_items") as batch_op:
        batch_op.alter_column("product_id", existing_type=sa.Uuid(), nullable=True)
        if "item_type" not in sale_item_cols:
            batch_op.add_column(
                sa.Column(
                    "item_type",
                    sa.String(length=16),
                    nullable=False,
                    server_default="product",
                )
            )
        if "service_id" not in sale_item_cols:
            batch_op.add_column(sa.Column("service_id", sa.Uuid(), nullable=True))
            batch_op.create_foreign_key(
                "fk_sale_items_service_id_services",
                "services",
                ["service_id"],
                ["id"],
            )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    sale_item_cols = {col["name"] for col in inspector.get_columns("sale_items")}
    with op.batch_alter_table("sale_items") as batch_op:
        if "service_id" in sale_item_cols:
            batch_op.drop_constraint("fk_sale_items_service_id_services", type_="foreignkey")
            batch_op.drop_column("service_id")
        if "item_type" in sale_item_cols:
            batch_op.drop_column("item_type")
        batch_op.alter_column("product_id", existing_type=sa.Uuid(), nullable=False)

    service_cols = {col["name"] for col in inspector.get_columns("services")}
    if "category_id" in service_cols:
        with op.batch_alter_table("services") as batch_op:
            batch_op.drop_index("ix_services_category_id")
            batch_op.drop_constraint("fk_services_category_id_categories", type_="foreignkey")
            batch_op.drop_column("category_id")
