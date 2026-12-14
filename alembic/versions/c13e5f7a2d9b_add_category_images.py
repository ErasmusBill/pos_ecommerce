"""add category images

Revision ID: c13e5f7a2d9b
Revises: 89369cc355ce
Create Date: 2026-12-14 10:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = "c13e5f7a2d9b"
down_revision: Union[str, Sequence[str], None] = "89369cc355ce"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column("image_url", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.add_column(
        "categories",
        sa.Column("blurhash", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.add_column(
        "categories",
        sa.Column("thumbnail", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("categories", "thumbnail")
    op.drop_column("categories", "blurhash")
    op.drop_column("categories", "image_url")
