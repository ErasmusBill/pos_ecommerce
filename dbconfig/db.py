from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

import common.tenancy  # noqa: F401
import audit.models  # noqa: F401
from config import settings
from tenancy.constants import DEFAULT_TENANT_ID
from tenancy.models import Tenant

connect_args = (
    {"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {}
)

engine = create_async_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def create_db_and_tables() -> None:
    # Import model modules here so SQLModel registers every table before create_all
    import tenancy.models  # noqa: F401
    import cart.models  # noqa: F401
    import discount.models  # noqa: F401
    import inventory.models  # noqa: F401
    import newsletter.models  # noqa: F401
    import notification.models  # noqa: F401
    import payments.models  # noqa: F401
    import sales.models  # noqa: F401
    import services.models  # noqa: F401
    import users.models  # noqa: F401
    

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)

    async with AsyncSessionLocal() as session:
        if await session.get(Tenant, DEFAULT_TENANT_ID) is None:
            session.add(
                Tenant(
                    id=DEFAULT_TENANT_ID,
                    name="Default Tenant",
                    slug="default",
                )
            )
            await session.commit()


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
