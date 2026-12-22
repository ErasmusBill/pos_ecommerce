import asyncio

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel

import cart.models  # noqa: F401
import discount.models  # noqa: F401
import inventory.models  # noqa: F401
import notification.models  # noqa: F401
import payments.models  # noqa: F401
import sales.models  # noqa: F401
import tenancy.models  # noqa: F401
import users.models  # noqa: F401
from common.utils import verify_password
from dbconfig.seed_superadmin import seed_superadmin
from tenancy.constants import DEFAULT_TENANT_ID
from tenancy.models import TenantMembership, TenantMemberRole
from users.models import Role, User, UserRoleLink


def test_seed_superadmin_is_idempotent() -> None:
    async def run() -> None:
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        session_factory = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
        async with engine.begin() as conn:
            await connection_create(conn)

        async with session_factory() as session:
            u1 = await seed_superadmin(session, "admin@example.com", "StrongPass123!")
            u2 = await seed_superadmin(session, "admin@example.com", "StrongPass123!")
            assert u1.id == u2.id
            assert await session.scalar(select(func.count()).select_from(User)) == 1
            assert u2.is_superuser is True
            assert u2.is_active is True
            assert u2.is_email_verified is True
            assert verify_password("StrongPass123!", u2.hashed_password)

            role = await session.scalar(select(Role).where(Role.name == "superadmin"))
            assert role is not None
            assert await session.get(UserRoleLink, (u2.id, role.id)) is not None

            membership = await session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == DEFAULT_TENANT_ID,
                    TenantMembership.user_id == u2.id,
                )
            )
            assert membership is not None
            assert membership.role == TenantMemberRole.OWNER

        await engine.dispose()

    async def connection_create(conn) -> None:
        await conn.run_sync(SQLModel.metadata.create_all)

    asyncio.run(run())
