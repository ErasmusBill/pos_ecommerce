import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import Index, UniqueConstraint, text
from sqlmodel import Field

from common.models import BaseDBModel


class TenantMemberRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    STAFF = "staff"
    CUSTOMER = "customer"


class TenantRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Tenant(BaseDBModel, table=True):
    __tablename__ = "tenants"

    name: str
    slug: str = Field(index=True, unique=True)
    is_active: bool = Field(default=True)
    storefront_layout: str = Field(default="editorial", max_length=24)
    storefront_logo_url: str | None = None
    theme_primary_color: str = Field(default="#2563EB", max_length=7)
    theme_secondary_color: str = Field(default="#E5E7EB", max_length=7)
    theme_accent_color: str = Field(default="#16A34A", max_length=7)
    theme_background_color: str = Field(default="#FFFFFF", max_length=7)
    theme_text_color: str = Field(default="#111827", max_length=7)
    theme_font_family: str = Field(default="Inter", max_length=40)
    storefront_currency: str = Field(default="GHS", max_length=3)
    storefront_locale: str = Field(default="en-GH", max_length=16)
    storefront_announcement: str | None = Field(default=None, max_length=120)
    storefront_hero_eyebrow: str | None = Field(default=None, max_length=48)
    storefront_hero_title: str | None = Field(default=None, max_length=60)
    storefront_hero_emphasis: str | None = Field(default=None, max_length=60)
    storefront_hero_description: str | None = Field(default=None, max_length=220)
    storefront_hero_background_template: str = Field(default="bloom", max_length=16)
    storefront_hero_background_image_url: str | None = Field(default=None, max_length=2048)
    storefront_hero_overlay_color: str = Field(default="#fffaf8", max_length=7)
    storefront_hero_overlay_opacity: int = Field(default=24, ge=0, le=90)
    storefront_button_text: str | None = Field(default=None, max_length=32)
    storefront_button_shape: str | None = Field(default=None, max_length=8)
    storefront_footer_tagline: str | None = Field(default=None, max_length=90)
    storefront_footer_note: str | None = Field(default=None, max_length=90)
    storefront_catalog_eyebrow: str | None = Field(default=None, max_length=48)
    storefront_catalog_title: str | None = Field(default=None, max_length=60)
    storefront_catalog_subtitle: str | None = Field(default=None, max_length=120)
    storefront_catalog_background_color: str | None = Field(default=None, max_length=7)
    storefront_product_card_background_color: str | None = Field(default=None, max_length=7)
    storefront_product_card_radius: int | None = Field(default=None, ge=0, le=28)
    storefront_catalog_columns: int | None = Field(default=None)
    storefront_footer_background_color: str | None = Field(default=None, max_length=7)
    storefront_footer_phone: str | None = Field(default=None, max_length=32)
    storefront_footer_location: str | None = Field(default=None, max_length=160)
    storefront_footer_instagram_url: str | None = Field(default=None, max_length=300)
    storefront_footer_facebook_url: str | None = Field(default=None, max_length=300)
    storefront_footer_tiktok_url: str | None = Field(default=None, max_length=300)
    storefront_footer_whatsapp_url: str | None = Field(default=None, max_length=300)


class TenantMembership(BaseDBModel, table=True):
    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_tenant_membership"),
        Index(
            "uq_tenant_single_active_owner",
            "tenant_id",
            unique=True,
            sqlite_where=text("role = 'OWNER' AND is_active = 1"),
            postgresql_where=text("role = 'OWNER' AND is_active IS TRUE"),
        ),
    )

    tenant_id: uuid.UUID = Field(foreign_key="tenants.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    role: TenantMemberRole = Field(default=TenantMemberRole.STAFF)
    is_active: bool = Field(default=True)


class TenantRequest(BaseDBModel, table=True):
    """User-submitted request to create and own a new shop/tenant."""

    __tablename__ = "tenant_requests"

    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    user_name: str = Field(max_length=255)
    user_email: str = Field(max_length=255)
    shop_name: str = Field(max_length=120)
    requested_slug: str = Field(index=True, max_length=80)
    message: str | None = Field(default=None, max_length=1000)
    status: TenantRequestStatus = Field(default=TenantRequestStatus.PENDING, index=True)
    admin_note: str | None = Field(default=None, max_length=1000)
    reviewed_by_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    reviewed_at: datetime | None = None
    tenant_id: uuid.UUID | None = Field(default=None, foreign_key="tenants.id", index=True)
