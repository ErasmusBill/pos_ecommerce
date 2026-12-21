import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from common.cache import CacheDep
from common.utils import decode_jwt_token
from dbconfig.db import get_session
from users.authorization import is_superadmin
from users.schema import UserRead
from users.selectors import get_user_by_id
from users.models import User
from users.services import access_blocklist_cache_key

bearer_scheme = HTTPBearer(auto_error=True)
optional_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: CacheDep,
) -> UserRead:
    """Validate Bearer JWT, check Redis blocklist, and return the active UserRead."""
    payload = decode_jwt_token(credentials.credentials, expected_type="access")
    jti = payload.get("jti")
    sub = payload.get("sub")
    if not jti or not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if await cache.get(access_blocklist_cache_key(jti)) is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = uuid.UUID(sub)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = await get_user_by_id(session, user_id, cache=cache)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )
    token_version = await session.scalar(select(User.auth_version).where(User.id == user_id))
    if int(payload.get("ver", 0)) != int(token_version or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUserDep = Annotated[UserRead, Depends(get_current_user)]


async def get_optional_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: CacheDep,
) -> UserRead | None:
    """Authenticate when a caller provides a bearer token, otherwise allow anonymous access."""
    credentials = await optional_bearer_scheme(request)
    if credentials is None:
        return None
    return await get_current_user(credentials, session, cache)


OptionalCurrentUserDep = Annotated[
    UserRead | None,
    Depends(get_optional_current_user),
]


async def require_superuser(current_user: CurrentUserDep) -> UserRead:
    """Allow access only to platform superadmins."""
    if not is_superadmin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin privileges required",
        )
    if not current_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A verified superadmin account is required",
        )
    return current_user


def require_permission(permission_name: str) -> Callable[..., Coroutine[Any, Any, UserRead]]:
    """Dependency factory enforcing RBAC permission checks (superadmins bypass)."""

    async def _permission_checker(current_user: CurrentUserDep) -> UserRead:
        if is_superadmin(current_user):
            return current_user
        user_permissions = {
            perm.name for role in current_user.roles for perm in role.permissions
        }
        if permission_name not in user_permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission_name}",
            )
        return current_user

    return _permission_checker
