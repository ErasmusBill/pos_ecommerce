import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.utils import decode_jwt_token
from dbconfig.db import get_session
from users.schema import UserRead
from users.selectors import get_user_by_id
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
    """Allow access only to superusers."""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superuser privileges required",
        )
    return current_user


def require_permission(permission_name: str) -> Callable[..., Coroutine[Any, Any, UserRead]]:
    """Dependency factory enforcing RBAC permission checks (superusers bypass)."""

    async def _permission_checker(current_user: CurrentUserDep) -> UserRead:
        if current_user.is_superuser:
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
