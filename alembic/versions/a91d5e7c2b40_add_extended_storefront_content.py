"""add extended tenant storefront content and layout settings

Revision ID: a91d5e7c2b40
Revises: ef7a2b1c4d9e
Create Date: 2026-12-17 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a91d5e7c2b40"
down_revision: Union[str, Sequence[str], None] = "ef7a2b1c4d9e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TENANT_COLUMNS = (
    ("storefront_announcement", sa.String(length=120)),
    ("storefront_hero_eyebrow", sa.String(length=48)),
    ("storefront_hero_title", sa.String(length=60)),
    ("storefront_hero_emphasis", sa.String(length=60)),
    ("storefront_hero_description", sa.String(length=220)),
    ("storefront_button_text", sa.String(length=32)),
    ("storefront_button_shape", sa.String(length=8)),
    ("storefront_footer_tagline", sa.String(length=90)),
    ("storefront_footer_note", sa.String(length=90)),
    ("storefront_catalog_eyebrow", sa.String(length=48)),
    ("storefront_catalog_title", sa.String(length=60)),
    ("storefront_catalog_subtitle", sa.String(length=120)),
    ("storefront_catalog_background_color", sa.String(length=7)),
    ("storefront_product_card_background_color", sa.String(length=7)),
    ("storefront_product_card_radius", sa.Integer()),
    ("storefront_catalog_columns", sa.Integer()),
    ("storefront_footer_background_color", sa.String(length=7)),
)


def upgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenants")
    }
    for name, column_type in TENANT_COLUMNS:
        if name not in existing:
            op.add_column(
                "tenants",
                sa.Column(name, column_type, nullable=True),
            )


def downgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenants")
    }
    for name, _ in reversed(TENANT_COLUMNS):
        if name in existing:
            op.drop_column("tenants", name)
