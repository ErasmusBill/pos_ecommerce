import asyncio
from collections.abc import AsyncGenerator, Generator

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel

import cart.models  # noqa: F401
import discount.models  # noqa: F401
import inventory.models  # noqa: F401
import newsletter.models  # noqa: F401
import notification.models  # noqa: F401
import payments.models  # noqa: F401
import sales.models  # noqa: F401
import services.models  # noqa: F401
import tenancy.models  # noqa: F401
import users.models  # noqa: F401
from common.cache import InMemoryCache, RequestScopedCache, get_cache
from common.utils import create_access_token, hash_password
from dbconfig.db import get_session
from main import app
from tenancy.constants import DEFAULT_TENANT_ID
from tenancy.models import Tenant, TenantMembership, TenantMemberRole
from users.models import User


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Isolated TestClient backed by an in-memory SQLite DB and InMemoryCache."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    mem_cache = InMemoryCache()

    async def _init_db() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        async with session_factory() as session:
            session.add(
                Tenant(id=DEFAULT_TENANT_ID, name="Default Tenant", slug="default")
            )
            admin = User(
                first_name="Test",
                last_name="Admin",
                email="test-admin@example.com",
                hashed_password=hash_password("test-admin-password"),
                is_active=True,
                is_email_verified=True,
                is_superuser=True,
            )
            session.add(admin)
            await session.flush()
            session.add(
                TenantMembership(
                    tenant_id=DEFAULT_TENANT_ID,
                    user_id=admin.id,
                    role=TenantMemberRole.OWNER,
                )
            )
            await session.commit()
            token, _ = create_access_token(
                str(admin.id), {"tenant_id": str(DEFAULT_TENANT_ID)}
            )
            app.state.test_tenant_token = token

    asyncio.run(_init_db())

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    async def _override_cache(request: Request) -> RequestScopedCache:
        return RequestScopedCache(mem_cache, request)

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_cache] = _override_cache

    with TestClient(app) as test_client:
        test_client.headers.update(
            {
                "Authorization": f"Bearer {app.state.test_tenant_token}",
                "X-Tenant-ID": str(DEFAULT_TENANT_ID),
            }
        )
        yield test_client

    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())
