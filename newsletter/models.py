from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from common.models import TenantScoped


class NewsletterSubscriber(TenantScoped, table=True):
    """Storefront newsletter subscriber scoped to a tenant."""

    __tablename__ = "newsletter_subscribers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_newsletter_tenant_email"),
    )

    email: str = Field(index=True, max_length=255)
    is_active: bool = Field(default=True, index=True)
