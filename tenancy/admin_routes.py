import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from audit.service import new_audit_log
from common.pagination import PaginatedResponse, PaginationDep, paginate
from dbconfig.db import get_session
from tenancy.models import (
    Tenant,
    TenantMembership,
    TenantMemberRole,
    TenantRequest,
    TenantRequestStatus,
)
from tenancy.schema import (
    AdminTenantCreate,
    TenantMembershipRead,
    TenantOwnerAssign,
    TenantOwnerTransferResponse,
    TenantRead,
    TenantRequestApprove,
    TenantRequestApproveResponse,
    TenantRequestRead,
    TenantRequestReject,
)
from users.dependencies import require_superuser
from users.models import User
from users.schema import UserRead

router = APIRouter(prefix="/admin", tags=["admin"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]
PlatformAdminDep = Annotated[UserRead, Depends(require_superuser)]


async def _get_active_user_or_error(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected owner account is inactive",
        )
    return user


@router.get("/tenant-requests", response_model=PaginatedResponse[TenantRequestRead])
async def list_tenant_requests_route(
    session: SessionDep,
    pagination: PaginationDep,
    _: PlatformAdminDep,
    status_filter: TenantRequestStatus | None = Query(default=None, alias="status"),
) -> PaginatedResponse[TenantRequestRead]:
    """List shop creation requests with optional status filtering."""
    stmt = select(TenantRequest).order_by(TenantRequest.created_at.desc())
    if status_filter is not None:
        stmt = stmt.where(TenantRequest.status == status_filter)
    result = await paginate(session, stmt, pagination)
    return PaginatedResponse[TenantRequestRead](
        items=[TenantRequestRead.model_validate(item) for item in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        pages=result.pages,
    )


@router.post("/tenants", response_model=TenantRead, status_code=status.HTTP_201_CREATED)
async def admin_create_tenant_route(
    data: AdminTenantCreate,
    session: SessionDep,
    admin: PlatformAdminDep,
) -> TenantRead:
    """Create a tenant and assign its initial active owner in one transaction."""
    if await session.scalar(select(Tenant.id).where(Tenant.slug == data.slug)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        )
    owner = await _get_active_user_or_error(session, data.owner_user_id)

    tenant = Tenant(name=data.name, slug=data.slug)
    session.add(tenant)
    try:
        await session.flush()
        membership = TenantMembership(
            tenant_id=tenant.id,
            user_id=owner.id,
            role=TenantMemberRole.OWNER,
            is_active=True,
        )
        session.add(membership)
        session.add(
            new_audit_log(
                actor=admin,
                action="tenant.created",
                target_type="tenant",
                target_id=str(tenant.id),
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                metadata={"slug": tenant.slug, "owner_user_id": str(owner.id)},
            )
        )
        session.add(
            new_audit_log(
                actor=admin,
                action="tenant.owner.assigned",
                target_type="user",
                target_id=str(owner.id),
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                metadata={"role": "owner"},
            )
        )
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


@router.post("/tenant-requests/{request_id}/approve", response_model=TenantRequestApproveResponse)
async def approve_tenant_request_route(
    request_id: uuid.UUID,
    data: TenantRequestApprove,
    session: SessionDep,
    admin: PlatformAdminDep,
) -> TenantRequestApproveResponse:
    """Approve a pending shop request, create its tenant, and assign its owner atomically."""
    req = await session.get(TenantRequest, request_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tenant request not found"
        )
    if req.status != TenantRequestStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Request has already been {req.status.value}",
        )
    if await session.scalar(select(Tenant.id).where(Tenant.slug == data.tenant_slug)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        )
    owner = await _get_active_user_or_error(session, data.owner_user_id)

    now = datetime.now(timezone.utc)
    tenant = Tenant(name=data.tenant_name, slug=data.tenant_slug)
    session.add(tenant)
    try:
        await session.flush()
        # Conditional update prevents concurrent double-approval of the same request.
        claim_result = await session.execute(
            update(TenantRequest)
            .where(
                TenantRequest.id == request_id,
                TenantRequest.status == TenantRequestStatus.PENDING,
            )
            .values(
                status=TenantRequestStatus.APPROVED,
                reviewed_by_id=admin.id,
                reviewed_at=now,
                tenant_id=tenant.id,
                updated_at=now,
            )
        )
        if claim_result.rowcount != 1:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Request has already been processed",
            )

        session.add(
            TenantMembership(
                tenant_id=tenant.id,
                user_id=owner.id,
                role=TenantMemberRole.OWNER,
                is_active=True,
            )
        )
        session.add(
            new_audit_log(
                actor=admin,
                action="tenant.request.approved",
                target_type="tenant_request",
                target_id=str(request_id),
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                metadata={"slug": tenant.slug, "owner_user_id": str(owner.id)},
            )
        )
        session.add(
            new_audit_log(
                actor=admin,
                action="tenant.owner.assigned",
                target_type="user",
                target_id=str(owner.id),
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                metadata={"role": "owner"},
            )
        )
        await session.commit()
        await session.refresh(tenant)
        await session.refresh(req)
    except HTTPException:
        raise
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tenant with this slug already exists",
        ) from exc
    except Exception:
        await session.rollback()
        raise

    return TenantRequestApproveResponse(
        request=TenantRequestRead.model_validate(req),
        tenant=TenantRead.model_validate(tenant),
    )


@router.post("/tenant-requests/{request_id}/reject", response_model=TenantRequestRead)
async def reject_tenant_request_route(
    request_id: uuid.UUID,
    session: SessionDep,
    admin: PlatformAdminDep,
    data: TenantRequestReject | None = None,
) -> TenantRequestRead:
    """Reject a pending shop request."""
    req = await session.get(TenantRequest, request_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tenant request not found"
        )
    if req.status != TenantRequestStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Request has already been {req.status.value}",
        )

    now = datetime.now(timezone.utc)
    admin_note = data.admin_note if data is not None else None
    try:
        claim_result = await session.execute(
            update(TenantRequest)
            .where(
                TenantRequest.id == request_id,
                TenantRequest.status == TenantRequestStatus.PENDING,
            )
            .values(
                status=TenantRequestStatus.REJECTED,
                admin_note=admin_note,
                reviewed_by_id=admin.id,
                reviewed_at=now,
                updated_at=now,
            )
        )
        if claim_result.rowcount != 1:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Request has already been processed",
            )
        session.add(
            new_audit_log(
                actor=admin,
                action="tenant.request.rejected",
                target_type="tenant_request",
                target_id=str(request_id),
                metadata={"admin_note": admin_note} if admin_note else {},
            )
        )
        await session.commit()
        await session.refresh(req)
    except HTTPException:
        raise
    except Exception:
        await session.rollback()
        raise
    return TenantRequestRead.model_validate(req)


@router.put("/tenants/{tenant_id}/owner", response_model=TenantOwnerTransferResponse)
async def transfer_tenant_owner_route(
    tenant_id: uuid.UUID,
    data: TenantOwnerAssign,
    session: SessionDep,
    admin: PlatformAdminDep,
) -> TenantOwnerTransferResponse:
    """Transfer tenant ownership atomically, demoting previous owners to admin."""
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    new_owner = await _get_active_user_or_error(session, data.user_id)
    now = datetime.now(timezone.utc)

    try:
        existing_owners = (
            await session.scalars(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.role == TenantMemberRole.OWNER,
                    TenantMembership.user_id != new_owner.id,
                )
            )
        ).all()
        for prev_owner in existing_owners:
            prev_owner.role = TenantMemberRole.ADMIN
            prev_owner.updated_at = now
        if existing_owners:
            # Flush demotions before activating the new owner so the unique active owner index is satisfied.
            await session.flush()

        target_membership = await session.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.user_id == new_owner.id,
            )
        )
        if target_membership is None:
            target_membership = TenantMembership(
                tenant_id=tenant_id,
                user_id=new_owner.id,
                role=TenantMemberRole.OWNER,
                is_active=True,
            )
            session.add(target_membership)
        else:
            target_membership.role = TenantMemberRole.OWNER
            target_membership.is_active = True
            target_membership.updated_at = now

        session.add(
            new_audit_log(
                actor=admin,
                action="tenant.owner.assigned",
                target_type="user",
                target_id=str(new_owner.id),
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                metadata={"role": "owner", "demoted_count": len(existing_owners)},
            )
        )
        await session.commit()
        await session.refresh(tenant)
        await session.refresh(target_membership)
    except Exception:
        await session.rollback()
        raise

    return TenantOwnerTransferResponse(
        tenant=TenantRead.model_validate(tenant),
        owner=TenantMembershipRead.model_validate(target_membership),
    )
