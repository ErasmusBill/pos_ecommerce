import asyncio
from decimal import Decimal

import pytest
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
import users.models  # noqa: F401
from cart.models import Cart, CartItem
from discount.models import Discount, DiscountUsage
from inventory.models import InventoryTransaction, Product
from notification.models import Notification
from payments.models import PaymentTransaction
from sales.models import DeliveryTracking, POSShift, Sale, SaleItem
from users.models import User
from dbconfig.seed import SEED_ADMIN_EMAIL, seed_data
from common.utils import verify_password
from users.schema import LoginRequest


def test_seed_data_is_idempotent() -> None:
    async def run() -> None:
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        session_factory = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
        async with engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)

        async with session_factory() as session:
            await seed_data(session, "demo-password-123")
            initial_quantities = {
                product.sku: product.quantity
                for product in (
                    await session.scalars(select(Product))
                ).all()
            }
            await seed_data(session, "demo-password-123")

            expected_counts = (
                (User, 1),
                (Product, 4),
                (Discount, 1),
                (Cart, 1),
                (CartItem, 2),
                (Sale, 2),
                (SaleItem, 3),
                (DeliveryTracking, 1),
                (PaymentTransaction, 1),
                (DiscountUsage, 1),
                (InventoryTransaction, 7),
                (Notification, 2),
                (POSShift, 1),
            )
            for model, expected_count in expected_counts:
                count = await session.scalar(
                    select(func.count()).select_from(model)
                )
                assert count == expected_count

            admin = await session.scalar(
                select(User).where(User.email == SEED_ADMIN_EMAIL)
            )
            assert admin is not None
            assert verify_password("demo-password-123", admin.hashed_password)
            assert LoginRequest(
                email=SEED_ADMIN_EMAIL, password="demo-password-123"
            ).email == SEED_ADMIN_EMAIL
            assert {
                product.sku: product.quantity
                for product in (await session.scalars(select(Product))).all()
            } == initial_quantities

            online_sale = await session.scalar(
                select(Sale).where(Sale.receipt_number == "SEED-ORD-0001")
            )
            assert online_sale is not None
            assert online_sale.total_amount == Decimal("18.45")
            assert online_sale.amount_paid == online_sale.total_amount

        await engine.dispose()

    asyncio.run(run())


def test_seed_data_requires_a_long_admin_password() -> None:
    async def run() -> None:
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        session_factory = async_sessionmaker(engine, class_=AsyncSession)
        async with session_factory() as session:
            with pytest.raises(ValueError, match="at least 8 characters"):
                await seed_data(session, "short")
        await engine.dispose()

    asyncio.run(run())
