import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr

from notification.models import NotificationChannel, NotificationType


class NotificationCreate(BaseModel):
    """Payload to create an in-app notification and optionally queue an email."""

    user_id: uuid.UUID
    title: str
    message: str
    notification_type: NotificationType = NotificationType.SYSTEM
    channel: NotificationChannel = NotificationChannel.IN_APP
    reference_id: str | None = None
    send_email_to: EmailStr | None = None


class NotificationRead(BaseModel):
    """Schema for returning a notification."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    message: str
    notification_type: NotificationType
    channel: NotificationChannel
    is_read: bool
    read_at: datetime | None
    reference_id: str | None
    created_at: datetime
    updated_at: datetime


class UnreadCountRead(BaseModel):
    """Unread notification badge count."""

    unread_count: int
