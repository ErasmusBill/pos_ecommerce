import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.rate_limit import rate_limit
from common.response import CustomResponse, DataResponse, MessageResponse
from dbconfig.db import get_session
from users.authorization import is_superadmin
from users.dependencies import (
    CurrentUserDep,
    OptionalCurrentUserDep,
    bearer_scheme,
    require_superuser,
)
from users.schema import (
    AccountActivationConfirm,
    ChangePasswordRequest,
    LoginRequest,
    LogoutRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    PermissionCreate,
    PermissionRead,
    ProfileUpdate,
    RefreshTokenRequest,
    ResendActivationRequest,
    RoleCreate,
    RoleRead,
    TokenResponseEnvelope,
    UserCreate,
    UserRead,
    UserStatusResponse,
    UserStatusUpdate,
    UserTenantMembershipRead,
    UserUpdate,
)
from users.selectors import (
    get_role_by_id,
    get_user_by_id,
    list_permissions,
    list_roles,
    list_users,
)
from users.services import (
    activate_account,
    assign_roles_to_user,
    change_user_password,
    confirm_password_reset,
    create_permission,
    create_role,
    create_user,
    delete_user,
    get_user_tenant_memberships,
    login_user,
    logout_user,
    refresh_access_token,
    request_password_reset,
    resend_activation_email,
    update_profile,
    update_user,
    update_user_status,
    upload_profile_avatar,
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]
PlatformAdminDep = Annotated[UserRead, Depends(require_superuser)]

router = APIRouter(prefix="/users", tags=["users"])


def _require_self_or_superuser(user_id: uuid.UUID, current_user: UserRead) -> None:
    if user_id != current_user.id and not is_superadmin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only manage your own account",
        )


# --- Auth routes (declared before /{user_id} to avoid UUID path conflicts) ---


@router.post(
    "/login",
    response_model=TokenResponseEnvelope,
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))],
)
async def login_route(data: LoginRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await login_user(session, data, cache)


@router.post(
    "/token/refresh",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
    response_model=TokenResponseEnvelope,
)
async def refresh_token_route(data: RefreshTokenRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await refresh_access_token(session, data, cache)


@router.post("/logout", response_model=MessageResponse)
async def logout_route(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
    cache: CacheDep,
    data: LogoutRequest | None = None,
) -> CustomResponse:
    return await logout_user(
        credentials.credentials,
        data.refresh_token if data is not None else None,
        cache,
    )


@router.get("/me", response_model=DataResponse[UserRead])
async def get_me_route(current_user: CurrentUserDep, session: SessionDep) -> CustomResponse:
    memberships = await get_user_tenant_memberships(session, current_user.id)
    user_data = current_user.model_copy(update={"tenant_memberships": memberships})
    return CustomResponse(
        message="Current user retrieved successfully",
        data=user_data,
        status_code=status.HTTP_200_OK,
    )


@router.get("/me/tenants", response_model=DataResponse[list[UserTenantMembershipRead]])
async def get_my_tenants_route(
    current_user: CurrentUserDep, session: SessionDep
) -> CustomResponse:
    memberships = await get_user_tenant_memberships(session, current_user.id)
    return CustomResponse(
        message="User tenant memberships retrieved successfully",
        data=memberships,
        status_code=status.HTTP_200_OK,
    )


# --- RBAC routes (declared before /{user_id} to avoid UUID path conflicts) ---


@router.post(
    "/permissions",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[PermissionRead],
)
async def create_permission_route(
    data: PermissionCreate, session: SessionDep, _: PlatformAdminDep
) -> CustomResponse:
    return await create_permission(session, data)


@router.get("/permissions", response_model=PaginatedResponse[PermissionRead])
async def list_permissions_route(
    session: SessionDep,
    pagination: PaginationDep,
    _: PlatformAdminDep,
) -> PaginatedResponse[PermissionRead]:
    return await list_permissions(session, pagination)


@router.post(
    "/roles",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[RoleRead],
)
async def create_role_route(
    data: RoleCreate, session: SessionDep, _: PlatformAdminDep
) -> CustomResponse:
    return await create_role(session, data)


@router.get("/roles", response_model=PaginatedResponse[RoleRead])
async def list_roles_route(
    session: SessionDep,
    pagination: PaginationDep,
    _: PlatformAdminDep,
) -> PaginatedResponse[RoleRead]:
    return await list_roles(session, pagination)


@router.get("/roles/{role_id}", response_model=RoleRead)
async def get_role_route(
    role_id: uuid.UUID, session: SessionDep, _: PlatformAdminDep
) -> RoleRead:
    role = await get_role_by_id(session, role_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
    return role


# --- Account activation & Password reset routes ---


@router.post(
    "/activate",
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))],
    response_model=DataResponse[UserRead],
)
async def activate_account_route(data: AccountActivationConfirm, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await activate_account(session, data, cache)


@router.post(
    "/activate/resend",
    dependencies=[Depends(rate_limit(max_requests=5, window_seconds=60))],
    response_model=MessageResponse,
)
async def resend_activation_route(data: ResendActivationRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await resend_activation_email(session, data, cache)


@router.post(
    "/password-reset/request",
    dependencies=[Depends(rate_limit(max_requests=5, window_seconds=60))],
    response_model=MessageResponse,
)
async def request_password_reset_route(data: PasswordResetRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await request_password_reset(session, data, cache)


@router.post(
    "/password-reset/confirm",
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))],
    response_model=MessageResponse,
)
async def confirm_password_reset_route(data: PasswordResetConfirm, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await confirm_password_reset(session, data, cache)


# --- User & Profile routes ---


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
    openapi_extra={"security": [{}, {"HTTPBearer": []}]},
    response_model=DataResponse[UserRead],
)
async def create_user_route(
    data: UserCreate,
    session: SessionDep,
    cache: CacheDep,
    current_user: OptionalCurrentUserDep,
) -> CustomResponse:
    if current_user is not None and is_superadmin(current_user) and not current_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A verified superadmin account is required",
        )
    if data.is_active is True and (
        current_user is None
        or not is_superadmin(current_user)
        or not current_user.is_email_verified
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superadmins can set account activation during user creation",
        )
    return await create_user(
        session, data, cache, actor=current_user if current_user and is_superadmin(current_user) else None
    )


@router.get("", response_model=PaginatedResponse[UserRead])
async def list_users_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    _: PlatformAdminDep,
    search: str | None = Query(default=None, description="Search by name or email"),
) -> PaginatedResponse[UserRead]:
    return await list_users(session, pagination, cache=cache, search=search)


@router.get("/{user_id}", response_model=UserRead)
async def get_user_route(
    user_id: uuid.UUID,
    session: SessionDep,
    cache: CacheDep,
    _: PlatformAdminDep,
) -> UserRead:
    user = await get_user_by_id(session, user_id, cache=cache)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


@router.patch("/{user_id}/status", response_model=UserStatusResponse)
async def update_user_status_route(
    user_id: uuid.UUID,
    data: UserStatusUpdate,
    session: SessionDep,
    cache: CacheDep,
    admin: PlatformAdminDep,
) -> CustomResponse:
    return await update_user_status(session, user_id, data, cache, actor=admin)


@router.patch("/{user_id}", response_model=DataResponse[UserRead])
async def update_user_route(
    user_id: uuid.UUID,
    data: UserUpdate,
    session: SessionDep,
    cache: CacheDep,
    admin: PlatformAdminDep,
) -> CustomResponse:
    return await update_user(session, user_id, data, cache, actor=admin)


@router.delete("/{user_id}", response_model=MessageResponse)
async def delete_user_route(
    user_id: uuid.UUID,
    session: SessionDep,
    cache: CacheDep,
    admin: PlatformAdminDep,
) -> CustomResponse:
    return await delete_user(session, user_id, cache, actor=admin)


@router.patch("/{user_id}/profile", response_model=DataResponse[UserRead])
async def update_profile_route(
    user_id: uuid.UUID,
    data: ProfileUpdate,
    session: SessionDep,
    cache: CacheDep,
    current_user: CurrentUserDep,
) -> CustomResponse:
    _require_self_or_superuser(user_id, current_user)
    return await update_profile(session, user_id, data, cache)


@router.post("/{user_id}/profile/avatar", response_model=DataResponse[UserRead])
async def upload_profile_avatar_route(
    user_id: uuid.UUID,
    session: SessionDep,
    cache: CacheDep,
    current_user: CurrentUserDep,
    file: UploadFile = File(...),
) -> CustomResponse:
    _require_self_or_superuser(user_id, current_user)
    return await upload_profile_avatar(session, user_id, file, cache)


@router.put("/{user_id}/roles", response_model=DataResponse[UserRead])
async def assign_roles_route(
    user_id: uuid.UUID,
    session: SessionDep,
    cache: CacheDep,
    _: PlatformAdminDep,
    role_ids: list[uuid.UUID] = Body(..., embed=True),
) -> CustomResponse:
    return await assign_roles_to_user(session, user_id, role_ids, cache)


@router.post("/{user_id}/change-password", response_model=DataResponse[UserRead])
async def change_password_route(
    user_id: uuid.UUID,
    data: ChangePasswordRequest,
    session: SessionDep,
    cache: CacheDep,
    current_user: CurrentUserDep,
) -> CustomResponse:
    _require_self_or_superuser(user_id, current_user)
    return await change_user_password(session, user_id, data, cache)
