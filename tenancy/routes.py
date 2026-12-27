from datetime import datetime, timezone
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dbconfig.db import get_session
from audit.service import new_audit_log
from common.images import delete_saved_image, process_image, save_processed_image
from common.rate_limit import rate_limit
from tenancy.models import (
    Tenant,
    TenantMembership,
    TenantMemberRole,
    TenantRequest,
    TenantRequestStatus,
)
from tenancy.schema import (
    TenantCreate,
    TenantMembershipCreate,
    TenantMembershipRead,
    TenantMembershipUpdate,
    TenantRead,
    TenantRequestCreate,
    TenantRequestRead,
    TenantStorefrontRead,
    TenantStorefrontSettingsUpdate,
    TenantUpdate,
)
from tenancy.dependencies import require_tenant_context
from users.authorization import is_superadmin
from users.dependencies import CurrentUserDep, require_superuser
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


@router.post(
    "/requests",
    response_model=TenantRequestRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))],
)
async def submit_tenant_request_route(
    data: TenantRequestCreate,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> TenantRequestRead:
    """Submit a shop creation request for platform superadmin review."""
    if await session.scalar(select(Tenant.id).where(Tenant.slug == data.requested_slug)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        )
    duplicate_pending = await session.scalar(
        select(TenantRequest.id).where(
            TenantRequest.user_id == current_user.id,
            TenantRequest.requested_slug == data.requested_slug,
            TenantRequest.status == TenantRequestStatus.PENDING,
        )
    )
    if duplicate_pending is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have a pending request for this slug",
        )

    user_name = f"{current_user.first_name} {current_user.last_name}".strip()
    tenant_request = TenantRequest(
        user_id=current_user.id,
        user_name=user_name or current_user.email,
        user_email=current_user.email,
        shop_name=data.shop_name,
        requested_slug=data.requested_slug,
        message=data.message,
        status=TenantRequestStatus.PENDING,
    )
    session.add(tenant_request)
    try:
        await session.commit()
        await session.refresh(tenant_request)
    except Exception:
        await session.rollback()
        raise
    return TenantRequestRead.model_validate(tenant_request)


@router.post("", response_model=TenantRead, status_code=status.HTTP_201_CREATED)
async def create_tenant_route(
    data: TenantCreate,
    session: SessionDep,
    admin: PlatformAdminDep,
) -> TenantRead:
    if await session.scalar(select(Tenant.id).where(Tenant.slug == data.slug)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        )

    tenant = Tenant(name=data.name.strip(), slug=data.slug)
    session.add(tenant)
    try:
        session.add(new_audit_log(
            actor=admin, action="tenant.created", target_type="tenant",
            target_id=str(tenant.id), tenant_id=tenant.id, tenant_name=tenant.name,
            metadata={"slug": tenant.slug},
        ))
        await session.commit()
        await session.refresh(tenant)
    except Exception:
        await session.rollback()
        raise
    return TenantRead.model_validate(tenant)


@router.get("", response_model=list[TenantRead])
async def list_tenants_route(
    session: SessionDep,
    current_user: CurrentUserDep,
) -> list[TenantRead]:
    """Return all tenants for superadmins, or active tenant memberships for signed-in users."""
    user_memberships = (
        await session.scalars(
            select(TenantMembership).where(
                TenantMembership.user_id == current_user.id,
                TenantMembership.is_active.is_(True),
            )
        )
    ).all()
    role_by_tenant = {m.tenant_id: m.role for m in user_memberships}

    if is_superadmin(current_user):
        tenants = (await session.scalars(select(Tenant).order_by(Tenant.name))).all()
        return [
            TenantRead.model_validate(tenant).model_copy(
                update={"membership_role": role_by_tenant.get(tenant.id)}
            )
            for tenant in tenants
        ]

    if not role_by_tenant:
        return []
    tenants = (
        await session.scalars(
            select(Tenant)
            .where(
                Tenant.id.in_(list(role_by_tenant.keys())),
                Tenant.is_active.is_(True),
            )
            .order_by(Tenant.name)
        )
    ).all()
    return [
        TenantRead.model_validate(tenant).model_copy(
            update={"membership_role": role_by_tenant[tenant.id]}
        )
        for tenant in tenants
    ]


@router.patch("/{tenant_id}", response_model=TenantRead)
async def update_tenant_route(
    tenant_id: uuid.UUID,
    data: TenantUpdate,
    session: SessionDep,
    admin: PlatformAdminDep,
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

    old_active = tenant.is_active
    for field, value in updates.items():
        setattr(tenant, field, value)
    try:
        if updates:
            session.add(new_audit_log(
                actor=admin,
                action=("tenant.activated" if tenant.is_active else "tenant.deactivated")
                if "is_active" in updates and old_active != tenant.is_active else "tenant.updated",
                target_type="tenant", target_id=str(tenant.id),
                tenant_id=tenant.id, tenant_name=tenant.name,
                metadata={"fields": sorted(updates.keys()), "is_active": tenant.is_active},
            ))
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


@router.patch(
    "/{tenant_id}/storefront",
    response_model=TenantRead,
    dependencies=[Depends(require_tenant_context)],
)
async def update_tenant_storefront_settings_route(
    tenant_id: uuid.UUID,
    data: TenantStorefrontSettingsUpdate,
    request: Request,
    session: SessionDep,
) -> TenantRead:
    """Persist public storefront appearance and currency for a tenant."""
    if getattr(request.state, "tenant_id", None) != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update the selected tenant's storefront settings",
        )

    tenant = await session.get(Tenant, tenant_id)
    if tenant is None or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(tenant, field, value)
    try:
        await session.commit()
        await session.refresh(tenant)
    except Exception:
        await session.rollback()
        raise
    return TenantRead.model_validate(tenant)


ALLOWED_IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/avif",
}
MAX_LOGO_BYTES = 5 * 1024 * 1024
MAX_HERO_IMAGE_BYTES = 10 * 1024 * 1024


async def _upload_storefront_image(
    *,
    tenant_id: uuid.UUID,
    file: UploadFile,
    request: Request,
    session: AsyncSession,
    subdir: str,
    field_name: str,
    max_size: tuple[int, int],
    max_bytes: int,
) -> TenantRead:
    if getattr(request.state, "tenant_id", None) != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update the selected tenant's storefront media",
        )
    if getattr(request.state, "tenant_role", None) not in {
        "owner",
        "admin",
        "staff",
        "platform_admin",
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active owner, admin, or staff membership required",
        )

    content_type = (file.content_type or "").lower()
    if content_type not in ALLOWED_IMAGE_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image MIME type. Allowed: JPEG, PNG, WebP, GIF, AVIF",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )
    if len(raw_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Image exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB",
        )

    tenant = await session.get(Tenant, tenant_id)
    if tenant is None or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    processed = process_image(raw_bytes, max_size=max_size)
    image_url, _ = save_processed_image(processed, subdir=subdir)
    old_url = getattr(tenant, field_name)
    setattr(tenant, field_name, image_url)
    tenant.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
        await session.refresh(tenant)
    except Exception:
        await session.rollback()
        delete_saved_image(image_url)
        raise

    if old_url and old_url != image_url:
        delete_saved_image(old_url)
    return TenantRead.model_validate(tenant)


@router.post(
    "/{tenant_id}/storefront/logo",
    response_model=TenantRead,
    dependencies=[Depends(require_tenant_context)],
)
async def upload_tenant_storefront_logo_route(
    tenant_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    file: UploadFile = File(...),
) -> TenantRead:
    """Upload and persist a tenant's storefront logo under /media/."""
    return await _upload_storefront_image(
        tenant_id=tenant_id,
        file=file,
        request=request,
        session=session,
        subdir="storefront/logos",
        field_name="storefront_logo_url",
        max_size=(600, 600),
        max_bytes=MAX_LOGO_BYTES,
    )


@router.post(
    "/{tenant_id}/storefront/hero-image",
    response_model=TenantRead,
    dependencies=[Depends(require_tenant_context)],
)
async def upload_tenant_storefront_hero_image_route(
    tenant_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    file: UploadFile = File(...),
) -> TenantRead:
    """Upload and persist a tenant's storefront hero background image under /media/."""
    return await _upload_storefront_image(
        tenant_id=tenant_id,
        file=file,
        request=request,
        session=session,
        subdir="storefront/heroes",
        field_name="storefront_hero_background_image_url",
        max_size=(1920, 1080),
        max_bytes=MAX_HERO_IMAGE_BYTES,
    )


@router.post(
    "/{tenant_id}/members",
    response_model=TenantMembershipRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_tenant_member_route(
    tenant_id: uuid.UUID,
    data: TenantMembershipCreate,
    session: SessionDep,
    admin: PlatformAdminDep,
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
        if data.role == TenantMemberRole.OWNER:
            session.add(new_audit_log(
                actor=admin, action="tenant.owner.assigned", target_type="user",
                target_id=str(data.user_id), tenant_id=tenant.id, tenant_name=tenant.name,
                metadata={"role": "owner"},
            ))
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
    admin: PlatformAdminDep,
) -> TenantMembershipRead:
    membership = await session.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant membership not found")
    old_role = membership.role
    updates = data.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(membership, field, value)
    try:
        owner_membership_touched = (
            old_role == TenantMemberRole.OWNER
            or membership.role == TenantMemberRole.OWNER
        ) and bool(updates)
        if owner_membership_touched:
            tenant = await session.get(Tenant, tenant_id)
            assigned = membership.role == TenantMemberRole.OWNER and membership.is_active
            session.add(new_audit_log(
                actor=admin,
                action="tenant.owner.assigned" if assigned else "tenant.owner.removed",
                target_type="user", target_id=str(user_id), tenant_id=tenant_id,
                tenant_name=tenant.name if tenant else None,
                metadata={"role": membership.role.value, "is_active": membership.is_active},
            ))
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
    admin: PlatformAdminDep,
) -> None:
    membership = await session.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant membership not found")
    if membership.role == TenantMemberRole.OWNER:
        tenant = await session.get(Tenant, tenant_id)
        session.add(new_audit_log(
            actor=admin, action="tenant.owner.removed", target_type="user",
            target_id=str(user_id), tenant_id=tenant_id,
            tenant_name=tenant.name if tenant else None, metadata={"role": "owner"},
        ))
    await session.delete(membership)
    await session.commit()
