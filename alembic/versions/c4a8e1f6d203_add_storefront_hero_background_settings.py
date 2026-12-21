"""add persistent storefront hero background settings

Revision ID: c4a8e1f6d203
Revises: a91d5e7c2b40
Create Date: 2026-12-17 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4a8e1f6d203"
down_revision: Union[str, Sequence[str], None] = "a91d5e7c2b40"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenants")
    }
    columns = (
        sa.Column(
            "storefront_hero_background_template",
            sa.String(length=16),
            nullable=False,
            server_default="bloom",
        ),
        sa.Column(
            "storefront_hero_background_image_url",
            sa.String(length=2048),
            nullable=True,
        ),
        sa.Column(
            "storefront_hero_overlay_color",
            sa.String(length=7),
            nullable=False,
            server_default="#fffaf8",
        ),
        sa.Column(
            "storefront_hero_overlay_opacity",
            sa.Integer(),
            nullable=False,
            server_default="24",
        ),
    )
    for column in columns:
        if column.name not in existing:
            op.add_column("tenants", column)


def downgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenants")
    }
    for name in (
        "storefront_hero_overlay_opacity",
        "storefront_hero_overlay_color",
        "storefront_hero_background_image_url",
        "storefront_hero_background_template",
    ):
        if name in existing:
            op.drop_column("tenants", name)
