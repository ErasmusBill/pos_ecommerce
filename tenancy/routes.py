import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dbconfig.db import get_session
from tenancy.models import Tenant, TenantMembership
from tenancy.schema import (
    TenantCreate,
    TenantMembershipCreate,
    TenantMembershipRead,
    TenantMembershipUpdate,
    TenantRead,
    TenantStorefrontRead,
    TenantUpdate,
)
from users.dependencies import require_superuser
from users.schema import UserRead
from users.selectors import get_user_by_id

SessionDep = Annotated[AsyncSession, Depends(get_session)]
PlatformAdminDep = Annotated[UserRead, Depends(require_superuser)]

router = APIRouter(prefix="/tenants", tags=["tenants"])


@router.get("/resolve/{slug}", response_model=TenantStorefrontRead)
async def resolve_tenant_storefront_route(
    slug: str,
    session: SessionDep,
) -> TenantStorefrontRead:
    tenant = await session.scalar(
        select(Tenant).where(
            Tenant.slug == slug.strip().lower(),
            Tenant.is_active.is_(True),
        )
    )
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant storefront not found",
        )
    return TenantStorefrontRead.model_validate(tenant)


@router.post("", response_model=TenantRead, status_code=status.HTTP_201_CREATED)
async def create_tenant_route(
    data: TenantCreate,
    session: SessionDep,
    _: PlatformAdminDep,
) -> TenantRead:
    if await session.scalar(select(Tenant.id).where(Tenant.slug == data.slug)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        )

    tenant = Tenant(name=data.name.strip(), slug=data.slug)
    session.add(tenant)
    try:
        await session.commit()
        await session.refresh(tenant)
    except Exception:
        await session.rollback()
        raise
    return TenantRead.model_validate(tenant)


@router.get("", response_model=list[TenantRead])
async def list_tenants_route(
    session: SessionDep,
    _: PlatformAdminDep,
) -> list[TenantRead]:
    tenants = (await session.scalars(select(Tenant).order_by(Tenant.name))).all()
    return [TenantRead.model_validate(tenant) for tenant in tenants]


@router.patch("/{tenant_id}", response_model=TenantRead)
async def update_tenant_route(
    tenant_id: uuid.UUID,
    data: TenantUpdate,
    session: SessionDep,
    _: PlatformAdminDep,
) -> TenantRead:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    updates = data.model_dump(exclude_unset=True)
    if "slug" in updates:
        existing = await session.scalar(
            select(Tenant.id).where(
                Tenant.slug == updates["slug"],
                Tenant.id != tenant_id,
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A tenant with this slug already exists",
            )

    for field, value in updates.items():
        setattr(tenant, field, value)
    try:
        await session.commit()
        await session.refresh(tenant)
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        ) from exc
    except Exception:
        await session.rollback()
        raise
    return TenantRead.model_validate(tenant)


@router.post(
    "/{tenant_id}/members",
    response_model=TenantMembershipRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_tenant_member_route(
    tenant_id: uuid.UUID,
    data: TenantMembershipCreate,
    session: SessionDep,
    _: PlatformAdminDep,
) -> TenantMembershipRead:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
    user = await get_user_by_id(session, data.user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    existing = await session.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == data.user_id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The user is already a member of this tenant",
        )

    membership = TenantMembership(
        tenant_id=tenant_id,
        user_id=data.user_id,
        role=data.role,
    )
    session.add(membership)
    try:
        await session.commit()
        await session.refresh(membership)
    except Exception:
        await session.rollback()
        raise
    return TenantMembershipRead.model_validate(membership)


@router.get("/{tenant_id}/members", response_model=list[TenantMembershipRead])
async def list_tenant_members_route(
    tenant_id: uuid.UUID,
    session: SessionDep,
    _: PlatformAdminDep,
) -> list[TenantMembershipRead]:
    if await session.get(Tenant, tenant_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
    members = (
        await session.scalars(
            select(TenantMembership)
            .where(TenantMembership.tenant_id == tenant_id)
            .order_by(TenantMembership.created_at)
        )
    ).all()
    return [TenantMembershipRead.model_validate(member) for member in members]


@router.patch(
    "/{tenant_id}/members/{user_id}",
    response_model=TenantMembershipRead,
)
async def update_tenant_member_route(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    data: TenantMembershipUpdate,
    session: SessionDep,
    _: PlatformAdminDep,
) -> TenantMembershipRead:
    membership = await session.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant membership not found")
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(membership, field, value)
    try:
        await session.commit()
        await session.refresh(membership)
    except Exception:
        await session.rollback()
        raise
    return TenantMembershipRead.model_validate(membership)


@router.delete("/{tenant_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_tenant_member_route(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    session: SessionDep,
    _: PlatformAdminDep,
) -> None:
    membership = await session.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant membership not found")
    await session.delete(membership)
    await session.commit()
