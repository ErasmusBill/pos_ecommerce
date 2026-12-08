import uuid

from sqlalchemy import Select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.pagination import PaginatedResponse, PaginationParams, paginate
from users.models import Permission, Role, User
from users.schema import PermissionRead, RoleRead, UserRead

USER_CACHE_TTL_SECONDS = 300
USERS_LIST_CACHE_TTL_SECONDS = 60
USERS_LIST_VERSION_KEY = "users:list:version"


def user_cache_key(user_id: uuid.UUID) -> str:
    return f"user:{user_id}"


def _user_base_query() -> Select[tuple[User]]:
    """Select User with profile and RBAC roles/permissions eagerly loaded."""
    return select(User).options(
        selectinload(User.profile),
        selectinload(User.roles).selectinload(Role.permissions),
    )


async def get_user_by_id(session: AsyncSession, user_id: uuid.UUID, cache: CacheBackend | None = None,) -> UserRead | None:

    """Fetch a single user by ID using cache-aside."""
    key = user_cache_key(user_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return UserRead.model_validate_json(cached)

    stmt = _user_base_query().where(User.id == user_id)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None:
        return None

    user_read = UserRead.model_validate(user)
    if cache is not None:
        await cache.set(key, user_read.model_dump_json(), ex=USER_CACHE_TTL_SECONDS)
    return user_read


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    """Fetch raw User ORM model by email (used for auth/uniqueness checks)."""
    stmt = _user_base_query().where(User.email == email)
    return (await session.execute(stmt)).scalar_one_or_none()


async def list_users(session: AsyncSession, params: PaginationParams, cache: CacheBackend | None = None, search: str | None = None,) -> PaginatedResponse[UserRead]:

    """Return paginated users with optional search and versioned list caching."""

    list_key: str | None = None

    if cache is not None:
        version = (await cache.get(USERS_LIST_VERSION_KEY)) or "0"
        normalized_search = (search or "").strip().lower()
        list_key = (
            f"users:list:v{version}:p={params.page}:s={params.page_size}:q={normalized_search}"
        )
        cached = await cache.get(list_key)
        if cached is not None:
            return PaginatedResponse[UserRead].model_validate_json(cached)

    stmt = _user_base_query().order_by(User.created_at.desc())
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                User.first_name.ilike(pattern),
                User.last_name.ilike(pattern),
                User.email.ilike(pattern),
            )
        )

    page_result = await paginate(session, stmt, params)
    response = PaginatedResponse[UserRead](
        items=[UserRead.model_validate(u) for u in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(
            list_key, response.model_dump_json(), ex=USERS_LIST_CACHE_TTL_SECONDS
        )
    return response


async def get_role_by_id(session: AsyncSession, role_id: uuid.UUID) -> RoleRead | None:
    """Fetch a single role with its permissions."""

    stmt = (
        select(Role)
        .options(selectinload(Role.permissions))
        .where(Role.id == role_id)
    )
    role = (await session.execute(stmt)).scalar_one_or_none()
    return RoleRead.model_validate(role) if role is not None else None


async def list_roles(session: AsyncSession, params: PaginationParams) -> PaginatedResponse[RoleRead]:
    
    """Return paginated roles with permissions."""
    stmt = select(Role).options(selectinload(Role.permissions)).order_by(Role.name)
    page_result = await paginate(session, stmt, params)
    return PaginatedResponse[RoleRead](
        items=[RoleRead.model_validate(r) for r in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )


async def list_permissions(session: AsyncSession, params: PaginationParams) -> PaginatedResponse[PermissionRead]:
    """Return paginated permissions."""
    stmt = select(Permission).order_by(Permission.name)
    page_result = await paginate(session, stmt, params)
    return PaginatedResponse[PermissionRead](
        items=[PermissionRead.model_validate(p) for p in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )
