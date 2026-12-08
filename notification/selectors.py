import uuid

from fastapi import status
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheBackend
from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from notification.models import Notification
from notification.schema import NotificationRead, UnreadCountRead

NOTIFICATION_CACHE_TTL_SECONDS = 60


def unread_count_cache_key(user_id: uuid.UUID) -> str:
    return f"notifications:unread:{user_id}"


def notifications_list_version_key(user_id: uuid.UUID) -> str:
    return f"notifications:list:version:{user_id}"


async def invalidate_notification_cache(cache: CacheBackend | None, user_id: uuid.UUID) -> None:
    """Invalidate a user's unread count and paginated notification list caches."""
    if cache is None:
        return
    await cache.delete(unread_count_cache_key(user_id))
    await cache.incr(notifications_list_version_key(user_id))


async def list_user_notifications(session: AsyncSession, user_id: uuid.UUID, params: PaginationParams, cache: CacheBackend | None = None, unread_only: bool = False) -> CustomResponse:
    """Return paginated notifications for a user with versioned caching."""
    list_key: str | None = None
    if cache is not None:
        version = (await cache.get(notifications_list_version_key(user_id))) or "0"
        list_key = (
            f"notifications:list:u={user_id}:v{version}"
            f":p={params.page}:s={params.page_size}:unread={unread_only}"
        )
        cached = await cache.get(list_key)
        if cached is not None:
            return CustomResponse(
                message="Notifications retrieved successfully",
                data=PaginatedResponse[NotificationRead].model_validate_json(cached),
                status_code=status.HTTP_200_OK,
            )

    stmt = (
        select(Notification)
        .where(Notification.user_id == user_id)
        .order_by(Notification.created_at.desc())
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))

    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[NotificationRead](
        items=[NotificationRead.model_validate(n) for n in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )

    if cache is not None and list_key is not None:
        await cache.set(list_key, response_data.model_dump_json(), ex=NOTIFICATION_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Notifications retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )


async def get_unread_count(session: AsyncSession, user_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Return the unread notification count for a user using cache-aside."""
    key = unread_count_cache_key(user_id)
    if cache is not None:
        cached = await cache.get(key)
        if cached is not None:
            return CustomResponse(
                message="Unread notification count retrieved",
                data=UnreadCountRead(unread_count=int(cached)),
                status_code=status.HTTP_200_OK,
            )

    stmt = (
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
    )
    count = (await session.execute(stmt)).scalar_one()

    if cache is not None:
        await cache.set(key, str(count), ex=NOTIFICATION_CACHE_TTL_SECONDS)

    return CustomResponse(
        message="Unread notification count retrieved",
        data=UnreadCountRead(unread_count=count),
        status_code=status.HTTP_200_OK,
    )
