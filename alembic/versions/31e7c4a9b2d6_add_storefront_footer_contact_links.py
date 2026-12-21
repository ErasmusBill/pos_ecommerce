"""add storefront footer contact and social links

Revision ID: 31e7c4a9b2d6
Revises: c4a8e1f6d203
Create Date: 2026-12-18 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "31e7c4a9b2d6"
down_revision: Union[str, Sequence[str], None] = "c4a8e1f6d203"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_COLUMNS = (
    ("storefront_footer_phone", 32),
    ("storefront_footer_location", 160),
    ("storefront_footer_instagram_url", 300),
    ("storefront_footer_facebook_url", 300),
    ("storefront_footer_tiktok_url", 300),
    ("storefront_footer_whatsapp_url", 300),
)


def upgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("tenants")}
    for name, length in _COLUMNS:
        if name not in existing:
            op.add_column("tenants", sa.Column(name, sa.String(length=length), nullable=True))


def downgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("tenants")}
    for name, _ in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("tenants", name)
