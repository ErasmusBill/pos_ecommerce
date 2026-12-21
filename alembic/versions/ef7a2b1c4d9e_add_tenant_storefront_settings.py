"""add persistent storefront appearance and currency settings

Revision ID: ef7a2b1c4d9e
Revises: b63c2f0d72a1
Create Date: 2026-12-17 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "ef7a2b1c4d9e"
down_revision: Union[str, Sequence[str], None] = "b63c2f0d72a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TENANT_COLUMNS = (
    ("storefront_logo_url", sa.String(), True, None),
    ("theme_primary_color", sa.String(length=7), False, "#2563EB"),
    ("theme_secondary_color", sa.String(length=7), False, "#E5E7EB"),
    ("theme_accent_color", sa.String(length=7), False, "#16A34A"),
    ("theme_background_color", sa.String(length=7), False, "#FFFFFF"),
    ("theme_text_color", sa.String(length=7), False, "#111827"),
    ("theme_font_family", sa.String(length=40), False, "Inter"),
    ("storefront_currency", sa.String(length=3), False, "GHS"),
    ("storefront_locale", sa.String(length=16), False, "en-GH"),
)


def upgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenants")
    }
    for name, column_type, nullable, default in TENANT_COLUMNS:
        if name in existing:
            continue
        op.add_column(
            "tenants",
            sa.Column(
                name,
                column_type,
                nullable=nullable,
                server_default=default,
            ),
        )


def downgrade() -> None:
    existing = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("tenants")
    }
    for name, _, _, _ in reversed(TENANT_COLUMNS):
        if name in existing:
            op.drop_column("tenants", name)
