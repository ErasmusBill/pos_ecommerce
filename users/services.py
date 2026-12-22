import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete as sql_delete, func, or_, update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.images import process_image, save_processed_image
from common.response import CustomResponse
from config import settings
from common.utils import (
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    generate_reset_token,
    hash_password,
    hash_token,
    verify_password,
)
from users.authorization import SUPERADMIN_ROLE_NAME, is_superadmin
from users.models import Permission, Profile, Role, User, UserRoleLink
from tenancy.models import Tenant, TenantMembership
from cart.models import Cart
from discount.models import DiscountUsage
from notification.models import Notification
from sales.models import POSShift, Sale
from users.schema import (
    AccountActivationConfirm,
    ChangePasswordRequest,
    LoginRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    PermissionCreate,
    PermissionRead,
    ProfileUpdate,
    RefreshTokenRequest,
    ResendActivationRequest,
    RoleCreate,
    RoleRead,
    TokenResponse,
    UserCreate,
    UserRead,
    UserStatusUpdate,
    UserTenantMembershipRead,
    UserUpdate,
)
from users.selectors import (
    USERS_LIST_VERSION_KEY,
    get_user_by_email,
    user_cache_key,
)
from users.tasks import send_activation_email_task, send_password_reset_email_task
from audit.service import new_audit_log


async def _invalidate_user_cache(cache: CacheBackend | None, user_id: uuid.UUID | None = None) -> None:
    """Invalidate single-user and paginated list caches after a DB commit."""
    if cache is None:
        return
    if user_id is not None:
        await cache.delete(user_cache_key(user_id))
    await cache.incr(USERS_LIST_VERSION_KEY)


async def _get_user_with_relations(session: AsyncSession, user_id: uuid.UUID) -> User:
    """Load a User ORM instance with profile and roles/permissions or raise 404."""
    stmt = (
        select(User)
        .options(
            selectinload(User.profile),
            selectinload(User.roles).selectinload(Role.permissions),
        )
        .where(User.id == user_id)
    )
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return user


async def _count_active_superadmins(session: AsyncSession) -> int:
    count = await session.scalar(
        select(func.count(User.id)).where(
            User.is_active.is_(True),
            or_(
                User.is_superuser.is_(True),
                User.id.in_(
                    select(UserRoleLink.user_id)
                    .join(Role, Role.id == UserRoleLink.role_id)
                    .where(Role.name == SUPERADMIN_ROLE_NAME)
                ),
            ),
        )
    )
    return count or 0


async def create_user(
    session: AsyncSession,
    data: UserCreate,
    cache: CacheBackend | None = None,
    actor: UserRead | None = None,
) -> CustomResponse:
    """Create a user and their 1:1 profile in a single atomic transaction."""
    existing = await get_user_by_email(session, data.email)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )

    user = User(
        first_name=data.first_name,
        last_name=data.last_name,
        email=data.email,
        hashed_password=hash_password(data.password),
        is_active=data.is_active is True,
        is_email_verified=data.is_active is True,
    )
    # Create the 1:1 profile alongside the user in the same transaction.
    profile = Profile(user=user)

    try:
        session.add(user)
        session.add(profile)
        if actor is not None:
            session.add(new_audit_log(
                actor=actor, action="user.created", target_type="user",
                target_id=str(user.id), metadata={"fields": ["first_name", "last_name", "email"]},
            ))
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache)
    if cache is not None and not user.is_active:
        raw_token, token_hash = generate_reset_token()
        await cache.set(
            activation_cache_key(token_hash),
            str(user.id),
            ex=ACTIVATION_TTL_SECONDS,
        )
        send_activation_email_task.delay(user.email, raw_token)
    created = await _get_user_with_relations(session, user.id)
    return CustomResponse(
        message="User created successfully",
        data=UserRead.model_validate(created),
        status_code=status.HTTP_201_CREATED,
    )


async def update_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    data: UserUpdate,
    cache: CacheBackend | None = None,
    actor: UserRead | None = None,
) -> CustomResponse:
    """Partially update a user's core fields and invalidate caches."""
    user = await _get_user_with_relations(session, user_id)
    updates = data.model_dump(exclude_unset=True)
    changing_active = "is_active" in updates and updates["is_active"] != user.is_active
    if changing_active and not updates["is_active"] and is_superadmin(user):
        if await _count_active_superadmins(session) <= 1:
            raise HTTPException(status_code=409, detail="The last active superadmin cannot be deactivated")

    if "email" in updates and updates["email"] != user.email:
        existing = await get_user_by_email(session, updates["email"])
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A user with this email already exists",
            )

    for field, value in updates.items():
        setattr(user, field, value)
    if updates.get("is_active") is True:
        user.is_email_verified = True
    if changing_active and updates.get("is_active") is False:
        user.auth_version += 1
    user.updated_at = datetime.now(timezone.utc)

    try:
        if actor is not None:
            session.add(new_audit_log(
                actor=actor,
                action="user.deactivated" if changing_active and not user.is_active else ("user.activated" if changing_active else "user.updated"),
                target_type="user", target_id=str(user.id),
                metadata={"fields": sorted(updates.keys())},
            ))
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user_id)
    updated = await _get_user_with_relations(session, user_id)
    return CustomResponse(
        message="User updated successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def update_user_status(
    session: AsyncSession,
    user_id: uuid.UUID,
    data: UserStatusUpdate,
    cache: CacheBackend | None = None,
    actor: UserRead | None = None,
) -> CustomResponse:
    user = await _get_user_with_relations(session, user_id)
    if user.is_active and is_superadmin(user) and not data.is_active:
        if await _count_active_superadmins(session) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The last active superadmin cannot be deactivated",
            )

    changed = user.is_active != data.is_active
    user.is_active = data.is_active
    if data.is_active:
        user.is_email_verified = True
    elif changed:
        user.auth_version += 1
    user.updated_at = datetime.now(timezone.utc)
    try:
        if actor is not None and changed:
            session.add(new_audit_log(
                actor=actor,
                action="user.deactivated" if not data.is_active else "user.activated",
                target_type="user", target_id=str(user.id),
                metadata={"is_active": data.is_active},
            ))
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user_id)
    updated = await _get_user_with_relations(session, user_id)
    return CustomResponse(
        message="User activated successfully" if data.is_active else "User deactivated successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def update_profile(session: AsyncSession, user_id: uuid.UUID, data: ProfileUpdate, cache: CacheBackend | None = None) -> CustomResponse:
    """Update (or create if missing) a user's 1:1 profile and invalidate caches."""
    user = await _get_user_with_relations(session, user_id)
    updates = data.model_dump(exclude_unset=True)

    if user.profile is None:
        user.profile = Profile(user_id=user.id, **updates)
    else:
        for field, value in updates.items():
            setattr(user.profile, field, value)
        user.profile.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user_id)
    updated = await _get_user_with_relations(session, user_id)
    return CustomResponse(
        message="Profile updated successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def delete_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    cache: CacheBackend | None = None,
    actor: UserRead | None = None,
) -> CustomResponse:
    """Delete a user, protecting the last active platform superadmin."""
    user = await _get_user_with_relations(session, user_id)
    if is_superadmin(user) and user.is_active:
        if await _count_active_superadmins(session) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The last active superadmin cannot be deleted",
            )

    open_shifts = await session.scalar(
        select(func.count(POSShift.id))
        .where(POSShift.cashier_id == user_id)
        .execution_options(skip_tenant_scope=True)
    )
    if open_shifts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is referenced by POS shifts; close or reassign them before deletion",
        )

    try:
        # Retain commerce records while removing nullable links to the deleted identity.
        await session.execute(sql_update(Sale).where(Sale.customer_id == user_id).values(customer_id=None).execution_options(skip_tenant_scope=True))
        await session.execute(sql_update(Sale).where(Sale.cashier_id == user_id).values(cashier_id=None).execution_options(skip_tenant_scope=True))
        await session.execute(sql_update(Cart).where(Cart.user_id == user_id).values(user_id=None).execution_options(skip_tenant_scope=True))
        await session.execute(sql_update(DiscountUsage).where(DiscountUsage.customer_id == user_id).values(customer_id=None).execution_options(skip_tenant_scope=True))
        await session.execute(sql_delete(Notification).where(Notification.user_id == user_id).execution_options(skip_tenant_scope=True))
        await session.execute(sql_delete(TenantMembership).where(TenantMembership.user_id == user_id))
        user.roles = []
        if actor is not None:
            session.add(new_audit_log(
                actor=actor, action="user.deleted", target_type="user",
                target_id=str(user.id), metadata={"business_records_preserved": True},
            ))
        await session.delete(user)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user_id)
    return CustomResponse(
        message="User deleted successfully",
        status_code=status.HTTP_200_OK,
    )


async def create_permission(session: AsyncSession, data: PermissionCreate) -> CustomResponse:
    """Create a new RBAC permission."""
    existing = (
        await session.execute(select(Permission).where(Permission.name == data.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Permission already exists",
        )

    permission = Permission(name=data.name, description=data.description)
    try:
        session.add(permission)
        await session.commit()
        await session.refresh(permission)
    except Exception:
        await session.rollback()
        raise

    return CustomResponse(
        message="Permission created successfully",
        data=PermissionRead.model_validate(permission),
        status_code=status.HTTP_201_CREATED,
    )


async def create_role(session: AsyncSession, data: RoleCreate) -> CustomResponse:
    """Create a role and attach any specified permissions atomically."""
    existing = (
        await session.execute(select(Role).where(Role.name == data.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Role already exists",
        )

    permissions: list[Permission] = []
    if data.permission_ids:
        stmt = select(Permission).where(Permission.id.in_(data.permission_ids))
        permissions = list((await session.execute(stmt)).scalars().all())
        if len(permissions) != len(set(data.permission_ids)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more permissions were not found",
            )

    role = Role(name=data.name, description=data.description, permissions=permissions)
    try:
        session.add(role)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    loaded = (
        await session.execute(
            select(Role)
            .options(selectinload(Role.permissions))
            .where(Role.id == role.id)
        )
    ).scalar_one()
    return CustomResponse(
        message="Role created successfully",
        data=RoleRead.model_validate(loaded),
        status_code=status.HTTP_201_CREATED,
    )


async def assign_roles_to_user(session: AsyncSession, user_id: uuid.UUID, role_ids: list[uuid.UUID], cache: CacheBackend | None = None) -> CustomResponse:
    """Replace a user's assigned roles atomically and invalidate caches."""
    user = await _get_user_with_relations(session, user_id)

    roles: list[Role] = []
    if role_ids:
        stmt = (
            select(Role)
            .options(selectinload(Role.permissions))
            .where(Role.id.in_(role_ids))
        )
        roles = list((await session.execute(stmt)).scalars().all())
        if len(roles) != len(set(role_ids)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more roles were not found",
            )

    will_be_superadmin = any(
        role.name == SUPERADMIN_ROLE_NAME for role in roles
    )
    if is_superadmin(user) and user.is_active and not will_be_superadmin:
        if await _count_active_superadmins(session) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The last active superadmin cannot be demoted",
            )

    user.roles = roles
    if not will_be_superadmin:
        # Retire the compatibility flag when an explicit role assignment
        # removes platform administrator access.
        user.is_superuser = False
    user.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user_id)
    updated = await _get_user_with_relations(session, user_id)
    return CustomResponse(
        message="Roles assigned successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def change_user_password(session: AsyncSession, user_id: uuid.UUID, data: ChangePasswordRequest, cache: CacheBackend | None = None) -> CustomResponse:
    """Change a user's password after verifying the current password."""
    user = await _get_user_with_relations(session, user_id)

    if not verify_password(data.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    if data.new_password == data.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from the current password",
        )

    if len(data.new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be at least 8 characters long",
        )

    user.hashed_password = hash_password(data.new_password)
    user.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user_id)
    updated = await _get_user_with_relations(session, user_id)
    return CustomResponse(
        message="Password changed successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


PASSWORD_RESET_TTL_SECONDS = settings.PASSWORD_RESET_TTL_SECONDS
ACTIVATION_TTL_SECONDS = settings.ACTIVATION_TTL_SECONDS


def password_reset_cache_key(token_hash: str) -> str:
    return f"pwd_reset:{token_hash}"


def activation_cache_key(token_hash: str) -> str:
    return f"activation:{token_hash}"


async def activate_account(session: AsyncSession, data: AccountActivationConfirm, cache: CacheBackend) -> CustomResponse:
    """Verify an activation token, mark the user active, and consume the token."""
    key = activation_cache_key(hash_token(data.token))
    user_id_raw = await cache.get(key)
    if user_id_raw is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired activation token",
        )

    user = await _get_user_with_relations(session, uuid.UUID(user_id_raw))
    user.is_active = True
    user.is_email_verified = True
    user.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await cache.delete(key)
    await _invalidate_user_cache(cache, user.id)
    updated = await _get_user_with_relations(session, user.id)
    return CustomResponse(
        message="Account activated successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def resend_activation_email(session: AsyncSession, data: ResendActivationRequest, cache: CacheBackend) -> CustomResponse:
    """Re-issue an activation token for an unverified user without leaking account status."""
    user = await get_user_by_email(session, data.email)
    if user is not None and not user.is_email_verified:
        raw_token, token_hash = generate_reset_token()
        await cache.set(
            activation_cache_key(token_hash),
            str(user.id),
            ex=ACTIVATION_TTL_SECONDS,
        )
        send_activation_email_task.delay(user.email, raw_token)

    return CustomResponse(
        message="If an inactive account with that email exists, an activation link has been sent.",
        status_code=status.HTTP_200_OK,
    )


async def upload_profile_avatar(session: AsyncSession, user_id: uuid.UUID, file: UploadFile, cache: CacheBackend | None = None) -> CustomResponse:
    """Compress, thumbnail, BlurHash, and save a user's profile avatar."""
    user = await _get_user_with_relations(session, user_id)
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty"
        )

    processed = process_image(raw_bytes, max_size=(600, 600), thumb_size=(150, 150))
    avatar_url, thumbnail_url = save_processed_image(processed, subdir="avatars")

    if user.profile is None:
        user.profile = Profile(
            user_id=user.id,
            avatar_url=avatar_url,
            avatar_thumbnail=thumbnail_url,
            avatar_blurhash=processed.blurhash,
        )
    else:
        user.profile.avatar_url = avatar_url
        user.profile.avatar_thumbnail = thumbnail_url
        user.profile.avatar_blurhash = processed.blurhash
        user.profile.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await _invalidate_user_cache(cache, user.id)
    updated = await _get_user_with_relations(session, user.id)
    return CustomResponse(
        message="Profile avatar uploaded successfully",
        data=UserRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


def refresh_token_cache_key(jti: str) -> str:
    return f"auth:refresh:{jti}"


def access_blocklist_cache_key(jti: str) -> str:
    return f"auth:blocklist:{jti}"


async def get_user_tenant_memberships(
    session: AsyncSession, user_id: uuid.UUID
) -> list[UserTenantMembershipRead]:
    """Return active tenant memberships for a user across active tenants."""
    rows = (
        await session.execute(
            select(TenantMembership, Tenant)
            .join(Tenant, Tenant.id == TenantMembership.tenant_id)
            .where(
                TenantMembership.user_id == user_id,
                TenantMembership.is_active.is_(True),
                Tenant.is_active.is_(True),
            )
            .order_by(Tenant.name)
        )
    ).all()
    return [
        UserTenantMembershipRead(
            tenant_id=tenant.id,
            name=tenant.name,
            slug=tenant.slug,
            role=membership.role.value,
            is_active=membership.is_active,
        )
        for membership, tenant in rows
    ]


async def login_user(session: AsyncSession, data: LoginRequest, cache: CacheBackend) -> CustomResponse:
    """Authenticate a user by email/password and issue JWT access + refresh tokens."""
    user = await get_user_by_email(session, data.email)
    if user is None or not verify_password(data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email before logging in",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    membership_reads = await get_user_tenant_memberships(session, user.id)
    tenant_id = data.tenant_id
    selected_role: str | None = None
    if tenant_id is not None:
        tenant = await session.get(Tenant, tenant_id)
        if tenant is None or not tenant.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant not found or inactive",
            )
        matched = next((m for m in membership_reads if m.tenant_id == tenant_id), None)
        if matched is None and not is_superadmin(user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not an active member of this tenant",
            )
        selected_role = matched.role if matched is not None else "platform_admin"
    elif len(membership_reads) == 1:
        tenant_id = membership_reads[0].tenant_id
        selected_role = membership_reads[0].role
    elif len(membership_reads) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Select a tenant by including tenant_id in the login request",
                "tenants": [
                    {
                        "id": str(m.tenant_id),
                        "name": m.name,
                        "slug": m.slug,
                        "role": m.role,
                    }
                    for m in membership_reads
                ],
            },
        )

    if tenant_id is not None:
        session.info["tenant_id"] = tenant_id
    tenant_claims = {"tenant_id": str(tenant_id)} if tenant_id is not None else {}
    tenant_claims["ver"] = user.auth_version
    access_token, _ = create_access_token(str(user.id), tenant_claims)
    refresh_token, refresh_jti, refresh_ttl = create_refresh_token(
        str(user.id), tenant_claims
    )
    await cache.set(refresh_token_cache_key(refresh_jti), str(user.id), ex=refresh_ttl)

    user_read = UserRead.model_validate(user).model_copy(
        update={"tenant_memberships": membership_reads}
    )
    return CustomResponse(
        message="Login successful",
        data=TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            tenant_id=tenant_id,
            tenant_role=selected_role,
            tenant_memberships=membership_reads,
            user=user_read,
        ),
        status_code=status.HTTP_200_OK,
    )


async def refresh_access_token(session: AsyncSession, data: RefreshTokenRequest, cache: CacheBackend) -> CustomResponse:
    """Rotate a valid refresh token and issue a new access + refresh token pair."""
    payload = decode_jwt_token(data.refresh_token, expected_type="refresh")
    jti = payload.get("jti")
    sub = payload.get("sub")
    if not jti or not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    key = refresh_token_cache_key(jti)
    stored_user_id = await cache.get(key)
    if stored_user_id != sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked or expired",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await _get_user_with_relations(session, uuid.UUID(sub))
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled"
        )
    if int(payload.get("ver", 0)) != user.auth_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    membership_reads = await get_user_tenant_memberships(session, user.id)
    tenant_claim = payload.get("tenant_id")
    tenant_id: uuid.UUID | None = None
    selected_role: str | None = None
    if tenant_claim is not None:
        try:
            tenant_id = uuid.UUID(str(tenant_claim))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid tenant claim",
            ) from exc
        matched = next((m for m in membership_reads if m.tenant_id == tenant_id), None)
        tenant = await session.get(Tenant, tenant_id)
        if (matched is None and not is_superadmin(user)) or tenant is None or not tenant.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant access is no longer available",
            )
        selected_role = matched.role if matched is not None else "platform_admin"
        session.info["tenant_id"] = tenant_id

    # Rotate: revoke old refresh token and issue a fresh pair.
    await cache.delete(key)
    tenant_claims = {"tenant_id": str(tenant_id)} if tenant_id is not None else {}
    tenant_claims["ver"] = user.auth_version
    access_token, _ = create_access_token(str(user.id), tenant_claims)
    new_refresh_token, new_jti, refresh_ttl = create_refresh_token(
        str(user.id), tenant_claims
    )
    await cache.set(refresh_token_cache_key(new_jti), str(user.id), ex=refresh_ttl)

    user_read = UserRead.model_validate(user).model_copy(
        update={"tenant_memberships": membership_reads}
    )
    return CustomResponse(
        message="Token refreshed successfully",
        data=TokenResponse(
            access_token=access_token,
            refresh_token=new_refresh_token,
            tenant_id=tenant_id,
            tenant_role=selected_role,
            tenant_memberships=membership_reads,
            user=user_read,
        ),
        status_code=status.HTTP_200_OK,
    )


async def logout_user(access_token: str, refresh_token: str | None, cache: CacheBackend) -> CustomResponse:
    """Revoke the current access token (blocklist until exp) and optional refresh token."""
    access_payload = decode_jwt_token(access_token, expected_type="access")
    access_jti = access_payload.get("jti")
    access_exp = access_payload.get("exp")
    if access_jti and access_exp:
        remaining = int(access_exp - datetime.now(timezone.utc).timestamp())
        if remaining > 0:
            await cache.set(access_blocklist_cache_key(access_jti), "1", ex=remaining)

    if refresh_token:
        refresh_payload = decode_jwt_token(refresh_token, expected_type="refresh")
        refresh_jti = refresh_payload.get("jti")
        if refresh_jti:
            await cache.delete(refresh_token_cache_key(refresh_jti))

    return CustomResponse(
        message="Logged out successfully",
        status_code=status.HTTP_200_OK,
    )


async def request_password_reset(session: AsyncSession, data: PasswordResetRequest, cache: CacheBackend) -> CustomResponse:
    """Generate a single-use reset token and queue a Celery email task."""
    user = await get_user_by_email(session, data.email)
    if user is not None and user.is_active:
        raw_token, token_hash = generate_reset_token()
        await cache.set(
            password_reset_cache_key(token_hash),
            str(user.id),
            ex=PASSWORD_RESET_TTL_SECONDS,
        )
        send_password_reset_email_task.delay(user.email, raw_token)

    return CustomResponse(
        message="If an account with that email exists, a password reset link has been sent.",
        status_code=status.HTTP_200_OK,
    )


async def confirm_password_reset(session: AsyncSession, data: PasswordResetConfirm, cache: CacheBackend) -> CustomResponse:
    """Verify a reset token, update the password atomically, and consume the token."""
    key = password_reset_cache_key(hash_token(data.token))
    user_id_raw = await cache.get(key)
    if user_id_raw is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset token",
        )

    user = await _get_user_with_relations(session, uuid.UUID(user_id_raw))
    user.hashed_password = hash_password(data.new_password)
    user.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    # Consume token immediately (single-use) and clear cached user data.
    await cache.delete(key)
    await _invalidate_user_cache(cache, user.id)
    return CustomResponse(
        message="Password has been reset successfully",
        status_code=status.HTTP_200_OK,
    )
