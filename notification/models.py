import uuid
from datetime import datetime
from enum import Enum

from sqlmodel import Field

from common.models import TenantScoped


class NotificationChannel(str, Enum):
    """Delivery channels for a notification."""

    IN_APP = "in_app"
    EMAIL = "email"
    BOTH = "both"


class NotificationType(str, Enum):
    """Domain categories for notifications."""

    ORDER_CONFIRMATION = "order_confirmation"
    PAYMENT_RECEIVED = "payment_received"
    DELIVERY_UPDATE = "delivery_update"
    LOW_STOCK_ALERT = "low_stock_alert"
    SYSTEM = "system"


class Notification(TenantScoped, table=True):
    """Persistent in-app notification with optional email dispatch."""

    __tablename__ = "notifications"

    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    title: str
    message: str
    notification_type: NotificationType = Field(default=NotificationType.SYSTEM)
    channel: NotificationChannel = Field(default=NotificationChannel.IN_APP)
    is_read: bool = Field(default=False, index=True)
    read_at: datetime | None = None
    reference_id: str | None = Field(default=None, index=True)


    def __repr__(self) -> str:
        return f"<Notification(id={self.id}, user_id={self.user_id}, title={self.title}, is_read={self.is_read})>"