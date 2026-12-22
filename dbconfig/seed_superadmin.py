"""Idempotent CLI to create or promote a production superadmin user.

Usage:
    python -m dbconfig.seed_superadmin --email user@example.com --password '<password>'
    # or via SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD environment variables
"""

import argparse
import asyncio
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.utils import hash_password
from dbconfig.db import AsyncSessionLocal, create_db_and_tables
from tenancy.constants import DEFAULT_TENANT_ID
from tenancy.models import Tenant, TenantMembership, TenantMemberRole
from users.models import Profile, Role, User, UserRoleLink


async def seed_superadmin(
    session: AsyncSession,
    email: str,
    password: str,
    first_name: str = "Super",
    last_name: str = "Admin",
) -> User:
    """Create or update a superadmin user with verified email, role, and default tenant membership."""
    cleaned_email = email.strip().lower()
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")

    transaction = (
        session.begin_nested() if session.in_transaction() else session.begin()
    )
    async with transaction:
        if await session.get(Tenant, DEFAULT_TENANT_ID) is None:
            session.add(
                Tenant(id=DEFAULT_TENANT_ID, name="Default Tenant", slug="default")
            )
            await session.flush()

        user = await session.scalar(select(User).where(User.email == cleaned_email))
        if user is None:
            user = User(
                first_name=first_name,
                last_name=last_name,
                email=cleaned_email,
                hashed_password=hash_password(password),
                is_active=True,
                is_email_verified=True,
                is_superuser=True,
            )
            session.add(user)
            await session.flush()
        else:
            user.hashed_password = hash_password(password)
            user.is_active = True
            user.is_email_verified = True
            user.is_superuser = True

        profile = await session.scalar(select(Profile).where(Profile.user_id == user.id))
        if profile is None:
            session.add(Profile(user_id=user.id, bio="Platform Superadmin"))

        superadmin_role = await session.scalar(
            select(Role).where(Role.name == "superadmin")
        )
        if superadmin_role is None:
            superadmin_role = Role(
                name="superadmin",
                description="Platform-wide superadmin role",
            )
            session.add(superadmin_role)
            await session.flush()

        role_link = await session.get(UserRoleLink, (user.id, superadmin_role.id))
        if role_link is None:
            session.add(UserRoleLink(user_id=user.id, role_id=superadmin_role.id))

        membership = await session.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == DEFAULT_TENANT_ID,
                TenantMembership.user_id == user.id,
            )
        )
        if membership is None:
            session.add(
                TenantMembership(
                    tenant_id=DEFAULT_TENANT_ID,
                    user_id=user.id,
                    role=TenantMemberRole.OWNER,
                )
            )
        else:
            membership.role = TenantMemberRole.OWNER
            membership.is_active = True

    return user


async def main() -> None:
    parser = argparse.ArgumentParser(description="Seed a production superadmin user.")
    parser.add_argument("--email", default=os.getenv("SUPERADMIN_EMAIL", ""))
    parser.add_argument("--password", default=os.getenv("SUPERADMIN_PASSWORD", ""))
    parser.add_argument("--first-name", default=os.getenv("SUPERADMIN_FIRST_NAME", "Super"))
    parser.add_argument("--last-name", default=os.getenv("SUPERADMIN_LAST_NAME", "Admin"))
    args = parser.parse_args()

    if not args.email or not args.password:
        raise SystemExit("Both --email and --password (or SUPERADMIN_EMAIL/SUPERADMIN_PASSWORD) are required.")

    await create_db_and_tables()
    async with AsyncSessionLocal() as session:
        user = await seed_superadmin(
            session,
            email=args.email,
            password=args.password,
            first_name=args.first_name,
            last_name=args.last_name,
        )
    print(f"Superadmin ready: {user.email} (id={user.id})")


if __name__ == "__main__":
    asyncio.run(main())
