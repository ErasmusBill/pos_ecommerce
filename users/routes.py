import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.rate_limit import rate_limit
from common.response import CustomResponse
from dbconfig.db import get_session
from users.dependencies import CurrentUserDep, bearer_scheme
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
    UserCreate,
    UserRead,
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
    login_user,
    logout_user,
    refresh_access_token,
    request_password_reset,
    resend_activation_email,
    update_profile,
    update_user,
    upload_profile_avatar,
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(prefix="/users", tags=["users"])


# --- Auth routes (declared before /{user_id} to avoid UUID path conflicts) ---


@router.post("/login", dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))])
async def login_route(data: LoginRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await login_user(session, data, cache)


@router.post("/token/refresh")
async def refresh_token_route(data: RefreshTokenRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await refresh_access_token(session, data, cache)


@router.post("/logout")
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


@router.get("/me")
async def get_me_route(current_user: CurrentUserDep) -> CustomResponse:
    return CustomResponse(
        message="Current user retrieved successfully",
        data=current_user,
        status_code=status.HTTP_200_OK,
    )


# --- RBAC routes (declared before /{user_id} to avoid UUID path conflicts) ---


@router.post("/permissions", status_code=status.HTTP_201_CREATED)
async def create_permission_route(data: PermissionCreate, session: SessionDep) -> CustomResponse:
    return await create_permission(session, data)


@router.get("/permissions", response_model=PaginatedResponse[PermissionRead])
async def list_permissions_route(session: SessionDep, pagination: PaginationDep) -> PaginatedResponse[PermissionRead]:
    return await list_permissions(session, pagination)


@router.post("/roles", status_code=status.HTTP_201_CREATED)
async def create_role_route(data: RoleCreate, session: SessionDep) -> CustomResponse:
    return await create_role(session, data)


@router.get("/roles", response_model=PaginatedResponse[RoleRead])
async def list_roles_route(session: SessionDep, pagination: PaginationDep) -> PaginatedResponse[RoleRead]:
    return await list_roles(session, pagination)


@router.get("/roles/{role_id}", response_model=RoleRead)
async def get_role_route(role_id: uuid.UUID, session: SessionDep) -> RoleRead:
    role = await get_role_by_id(session, role_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
    return role


# --- Account activation & Password reset routes ---


@router.post("/activate")
async def activate_account_route(data: AccountActivationConfirm, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await activate_account(session, data, cache)


@router.post("/activate/resend", dependencies=[Depends(rate_limit(max_requests=5, window_seconds=60))])
async def resend_activation_route(data: ResendActivationRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await resend_activation_email(session, data, cache)


@router.post("/password-reset/request", dependencies=[Depends(rate_limit(max_requests=5, window_seconds=60))])
async def request_password_reset_route(data: PasswordResetRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await request_password_reset(session, data, cache)


@router.post("/password-reset/confirm")
async def confirm_password_reset_route(data: PasswordResetConfirm, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await confirm_password_reset(session, data, cache)


# --- User & Profile routes ---


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_user_route(data: UserCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_user(session, data, cache)


@router.get("", response_model=PaginatedResponse[UserRead])
async def list_users_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    search: str | None = Query(default=None, description="Search by name or email"),
) -> PaginatedResponse[UserRead]:
    return await list_users(session, pagination, cache=cache, search=search)


@router.get("/{user_id}", response_model=UserRead)
async def get_user_route(user_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> UserRead:
    user = await get_user_by_id(session, user_id, cache=cache)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


@router.patch("/{user_id}")
async def update_user_route(user_id: uuid.UUID, data: UserUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_user(session, user_id, data, cache)


@router.delete("/{user_id}")
async def delete_user_route(user_id: uuid.UUID, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await delete_user(session, user_id, cache)


@router.patch("/{user_id}/profile")
async def update_profile_route(user_id: uuid.UUID, data: ProfileUpdate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await update_profile(session, user_id, data, cache)


@router.post("/{user_id}/profile/avatar")
async def upload_profile_avatar_route(user_id: uuid.UUID, session: SessionDep, cache: CacheDep, file: UploadFile = File(...)) -> CustomResponse:
    return await upload_profile_avatar(session, user_id, file, cache)


@router.put("/{user_id}/roles")
async def assign_roles_route(
    user_id: uuid.UUID,
    session: SessionDep,
    cache: CacheDep,
    role_ids: list[uuid.UUID] = Body(..., embed=True),
) -> CustomResponse:
    return await assign_roles_to_user(session, user_id, role_ids, cache)


@router.post("/{user_id}/change-password")
async def change_password_route(user_id: uuid.UUID, data: ChangePasswordRequest, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await change_user_password(session, user_id, data, cache)
