import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from notification.models import Notification, NotificationChannel
from notification.schema import NotificationCreate, NotificationRead
from notification.selectors import invalidate_notification_cache
from notification.tasks import send_notification_email_task


async def create_notification(session: AsyncSession, data: NotificationCreate, cache: CacheBackend | None = None) -> CustomResponse:
    """Create an in-app notification and optionally queue an email via Celery."""
    notification = Notification(**data.model_dump(exclude={"send_email_to"}))

    try:
        session.add(notification)
        await session.commit()
        await session.refresh(notification)
    except Exception:
        await session.rollback()
        raise

    await invalidate_notification_cache(cache, data.user_id)

    if data.channel in (NotificationChannel.EMAIL, NotificationChannel.BOTH) and data.send_email_to:
        send_notification_email_task.delay(str(data.send_email_to), data.title, data.message)

    return CustomResponse(
        message="Notification created successfully",
        data=NotificationRead.model_validate(notification),
        status_code=status.HTTP_201_CREATED,
    )


async def mark_notification_read(session: AsyncSession, notification_id: uuid.UUID, user_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Mark a single notification as read for its owner."""
    notification = (
        await session.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if notification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found"
        )

    if not notification.is_read:
        now = datetime.now(timezone.utc)
        notification.is_read = True
        notification.read_at = now
        notification.updated_at = now
        try:
            await session.commit()
            await session.refresh(notification)
        except Exception:
            await session.rollback()
            raise
        await invalidate_notification_cache(cache, user_id)

    return CustomResponse(
        message="Notification marked as read",
        data=NotificationRead.model_validate(notification),
        status_code=status.HTTP_200_OK,
    )


async def mark_all_notifications_read(session: AsyncSession, user_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Mark all unread notifications for a user as read."""
    now = datetime.now(timezone.utc)
    stmt = (
        update(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        .values(is_read=True, read_at=now, updated_at=now)
    )
    try:
        await session.execute(stmt)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_notification_cache(cache, user_id)
    return CustomResponse(
        message="All notifications marked as read",
        status_code=status.HTTP_200_OK,
    )


async def delete_notification(session: AsyncSession, notification_id: uuid.UUID, user_id: uuid.UUID, cache: CacheBackend | None = None) -> CustomResponse:
    """Delete a notification belonging to the user."""
    notification = (
        await session.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if notification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found"
        )

    try:
        await session.delete(notification)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_notification_cache(cache, user_id)
    return CustomResponse(
        message="Notification deleted successfully",
        status_code=status.HTTP_200_OK,
    )
