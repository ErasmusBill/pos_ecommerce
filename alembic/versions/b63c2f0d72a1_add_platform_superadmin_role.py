"""add the built-in platform superadmin role

Revision ID: b63c2f0d72a1
Revises: d082fb1b4e76
Create Date: 2026-12-17 00:00:00.000000
"""

from datetime import datetime, timezone
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b63c2f0d72a1"
down_revision: Union[str, Sequence[str], None] = "d082fb1b4e76"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SUPERADMIN_ROLE_NAME = "superadmin"


def upgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    roles = sa.Table("roles", metadata, autoload_with=bind)
    users = sa.Table("users", metadata, autoload_with=bind)
    user_roles = sa.Table("user_role_links", metadata, autoload_with=bind)

    role_id = bind.execute(
        sa.select(roles.c.id).where(roles.c.name == SUPERADMIN_ROLE_NAME)
    ).scalar_one_or_none()
    if role_id is None:
        role_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        bind.execute(
            roles.insert().values(
                id=role_id,
                created_at=now,
                updated_at=now,
                name=SUPERADMIN_ROLE_NAME,
                description=(
                    "Platform-wide system engineer: manage users, roles, "
                    "permissions, tenants, and tenant memberships; bypass "
                    "tenant-level authorization."
                ),
            )
        )

    existing_superadmins = sa.select(users.c.id).where(users.c.is_superuser.is_(True))
    existing_user_ids = list(bind.execute(existing_superadmins).scalars())
    for user_id in existing_user_ids:
        already_assigned = bind.execute(
            sa.select(user_roles.c.user_id).where(
                user_roles.c.user_id == user_id,
                user_roles.c.role_id == role_id,
            )
        ).first()
        if already_assigned is None:
            bind.execute(
                user_roles.insert().values(user_id=user_id, role_id=role_id)
            )


def downgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    roles = sa.Table("roles", metadata, autoload_with=bind)
    users = sa.Table("users", metadata, autoload_with=bind)
    user_roles = sa.Table("user_role_links", metadata, autoload_with=bind)
    role_permissions = sa.Table(
        "role_permission_links", metadata, autoload_with=bind
    )
    role_id = bind.execute(
        sa.select(roles.c.id).where(roles.c.name == SUPERADMIN_ROLE_NAME)
    ).scalar_one_or_none()
    if role_id is not None:
        superadmin_user_ids = sa.select(user_roles.c.user_id).where(
            user_roles.c.role_id == role_id
        )
        bind.execute(
            users.update()
            .where(users.c.id.in_(superadmin_user_ids))
            .values(is_superuser=True)
        )
        bind.execute(user_roles.delete().where(user_roles.c.role_id == role_id))
        bind.execute(
            role_permissions.delete().where(role_permissions.c.role_id == role_id)
        )
        bind.execute(roles.delete().where(roles.c.id == role_id))
