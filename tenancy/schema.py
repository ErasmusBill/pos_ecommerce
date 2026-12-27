import uuid
from datetime import datetime
import re
from urllib.parse import urlsplit
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tenancy.models import TenantMemberRole, TenantRequestStatus


def _normalize_tenant_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Name must not be blank")
    return normalized


def _normalize_tenant_slug(value: str) -> str:
    normalized = value.strip().lower()
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalized) is None:
        raise ValueError("Slug must contain lowercase letters, numbers, and hyphens only")
    return normalized


def _validate_hex_color(value: str | None) -> str | None:
    if value is not None and re.fullmatch(r"#[0-9A-Fa-f]{6}", value) is None:
        raise ValueError("Theme colors must use six-digit hex format, such as #2563EB")
    return value.upper() if value is not None else None


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=80)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _normalize_tenant_name(value)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        return _normalize_tenant_slug(value)


class TenantUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=80)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _normalize_tenant_name(value)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _normalize_tenant_slug(value)

    @model_validator(mode="after")
    def validate_patch(self) -> "TenantUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one tenant field must be provided")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Tenant fields cannot be set to null")
        return self


class TenantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    is_active: bool
    membership_role: TenantMemberRole | None = None
    storefront_layout: Literal["editorial", "marketplace"] = "editorial"
    storefront_logo_url: str | None = None
    theme_primary_color: str
    theme_secondary_color: str
    theme_accent_color: str
    theme_background_color: str
    theme_text_color: str
    theme_font_family: str
    storefront_currency: str
    storefront_locale: str
    storefront_announcement: str | None = None
    storefront_hero_eyebrow: str | None = None
    storefront_hero_title: str | None = None
    storefront_hero_emphasis: str | None = None
    storefront_hero_description: str | None = None
    storefront_hero_background_template: Literal[
        "bloom", "sunrise", "botanical", "coastal", "lavender"
    ]
    storefront_hero_background_image_url: str | None = None
    storefront_hero_overlay_color: str
    storefront_hero_overlay_opacity: int
    storefront_button_text: str | None = None
    storefront_button_shape: Literal["rounded", "pill", "square"] | None = None
    storefront_footer_tagline: str | None = None
    storefront_footer_note: str | None = None
    storefront_catalog_eyebrow: str | None = None
    storefront_catalog_title: str | None = None
    storefront_catalog_subtitle: str | None = None
    storefront_catalog_background_color: str | None = None
    storefront_product_card_background_color: str | None = None
    storefront_product_card_radius: int | None = None
    storefront_catalog_columns: Literal[2, 3, 4, 5] | None = None
    storefront_footer_background_color: str | None = None
    storefront_footer_phone: str | None = None
    storefront_footer_location: str | None = None
    storefront_footer_instagram_url: str | None = None
    storefront_footer_facebook_url: str | None = None
    storefront_footer_tiktok_url: str | None = None
    storefront_footer_whatsapp_url: str | None = None
    created_at: datetime
    updated_at: datetime


class TenantStorefrontRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    storefront_layout: Literal["editorial", "marketplace"] = "editorial"
    storefront_logo_url: str | None = None
    theme_primary_color: str
    theme_secondary_color: str
    theme_accent_color: str
    theme_background_color: str
    theme_text_color: str
    theme_font_family: str
    storefront_currency: str
    storefront_locale: str
    storefront_announcement: str | None = None
    storefront_hero_eyebrow: str | None = None
    storefront_hero_title: str | None = None
    storefront_hero_emphasis: str | None = None
    storefront_hero_description: str | None = None
    storefront_hero_background_template: Literal[
        "bloom", "sunrise", "botanical", "coastal", "lavender"
    ]
    storefront_hero_background_image_url: str | None = None
    storefront_hero_overlay_color: str
    storefront_hero_overlay_opacity: int
    storefront_button_text: str | None = None
    storefront_button_shape: Literal["rounded", "pill", "square"] | None = None
    storefront_footer_tagline: str | None = None
    storefront_footer_note: str | None = None
    storefront_catalog_eyebrow: str | None = None
    storefront_catalog_title: str | None = None
    storefront_catalog_subtitle: str | None = None
    storefront_catalog_background_color: str | None = None
    storefront_product_card_background_color: str | None = None
    storefront_product_card_radius: int | None = None
    storefront_catalog_columns: Literal[2, 3, 4, 5] | None = None
    storefront_footer_background_color: str | None = None
    storefront_footer_phone: str | None = None
    storefront_footer_location: str | None = None
    storefront_footer_instagram_url: str | None = None
    storefront_footer_facebook_url: str | None = None
    storefront_footer_tiktok_url: str | None = None
    storefront_footer_whatsapp_url: str | None = None


class TenantStorefrontSettingsUpdate(BaseModel):
    storefront_layout: Literal["editorial", "marketplace"] | None = None
    storefront_logo_url: str | None = None
    theme_primary_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    theme_secondary_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    theme_accent_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    theme_background_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    theme_text_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    theme_font_family: str | None = Field(default=None, min_length=1, max_length=40)
    storefront_currency: str | None = Field(default=None, min_length=3, max_length=3)
    storefront_locale: str | None = Field(default=None, min_length=2, max_length=16)
    storefront_announcement: str | None = Field(default=None, max_length=120)
    storefront_hero_eyebrow: str | None = Field(default=None, max_length=48)
    storefront_hero_title: str | None = Field(default=None, max_length=60)
    storefront_hero_emphasis: str | None = Field(default=None, max_length=60)
    storefront_hero_description: str | None = Field(default=None, max_length=220)
    storefront_hero_background_template: Literal[
        "bloom", "sunrise", "botanical", "coastal", "lavender"
    ] | None = None
    storefront_hero_background_image_url: str | None = Field(default=None, max_length=2048)
    storefront_hero_overlay_color: str | None = Field(
        default=None, pattern=r"^#[0-9A-Fa-f]{6}$"
    )
    storefront_hero_overlay_opacity: int | None = Field(default=None, ge=0, le=90)
    storefront_button_text: str | None = Field(default=None, max_length=32)
    storefront_button_shape: Literal["rounded", "pill", "square"] | None = None
    storefront_footer_tagline: str | None = Field(default=None, max_length=90)
    storefront_footer_note: str | None = Field(default=None, max_length=90)
    storefront_catalog_eyebrow: str | None = Field(default=None, max_length=48)
    storefront_catalog_title: str | None = Field(default=None, max_length=60)
    storefront_catalog_subtitle: str | None = Field(default=None, max_length=120)
    storefront_catalog_background_color: str | None = Field(
        default=None, pattern=r"^#[0-9A-Fa-f]{6}$"
    )
    storefront_product_card_background_color: str | None = Field(
        default=None, pattern=r"^#[0-9A-Fa-f]{6}$"
    )
    storefront_product_card_radius: int | None = Field(default=None, ge=0, le=28)
    storefront_catalog_columns: Literal[2, 3, 4, 5] | None = None
    storefront_footer_background_color: str | None = Field(
        default=None, pattern=r"^#[0-9A-Fa-f]{6}$"
    )
    storefront_footer_phone: str | None = Field(default=None, max_length=32)
    storefront_footer_location: str | None = Field(default=None, max_length=160)
    storefront_footer_instagram_url: str | None = Field(default=None, max_length=300)
    storefront_footer_facebook_url: str | None = Field(default=None, max_length=300)
    storefront_footer_tiktok_url: str | None = Field(default=None, max_length=300)
    storefront_footer_whatsapp_url: str | None = Field(default=None, max_length=300)

    @field_validator("storefront_footer_phone", "storefront_footer_location", mode="before")
    @classmethod
    def clear_blank_footer_text(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "storefront_footer_instagram_url",
        "storefront_footer_facebook_url",
        "storefront_footer_tiktok_url",
        "storefront_footer_whatsapp_url",
    )
    @classmethod
    def validate_footer_social_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Social links must be absolute HTTP(S) URLs")
        return normalized

    @field_validator("storefront_logo_url")
    @classmethod
    def validate_logo_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        if normalized.startswith("/media/"):
            return normalized
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Logo URL must be an absolute HTTP(S) URL or a /media/ path")
        return normalized

    @field_validator("storefront_hero_background_image_url")
    @classmethod
    def validate_hero_background_image_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        if normalized.startswith("/media/"):
            return normalized
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Hero background image URL must be an absolute HTTP(S) URL or a /media/ path")
        return normalized

    @field_validator(
        "theme_primary_color",
        "theme_secondary_color",
        "theme_accent_color",
        "theme_background_color",
        "theme_text_color",
        "storefront_hero_overlay_color",
        "storefront_catalog_background_color",
        "storefront_product_card_background_color",
        "storefront_footer_background_color",
    )
    @classmethod
    def normalize_theme_color(cls, value: str | None) -> str | None:
        return _validate_hex_color(value)

    @field_validator("storefront_currency", mode="before")
    @classmethod
    def normalize_storefront_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        currency = value.upper()
        if currency not in {"GHS", "NGN", "ZAR", "USD"}:
            raise ValueError("Storefront currency must be GHS, NGN, ZAR, or USD")
        return currency

    @field_validator("theme_font_family")
    @classmethod
    def validate_font_family(cls, value: str | None) -> str | None:
        supported = {"Inter", "Roboto", "Open Sans", "Lato", "Montserrat", "system-ui"}
        if value is not None and value not in supported:
            raise ValueError(f"Theme font must be one of: {', '.join(sorted(supported))}")
        return value

    @field_validator("storefront_locale")
    @classmethod
    def validate_storefront_locale(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", value) is None:
            raise ValueError("Storefront locale must look like en or en-GH")
        return value

    @model_validator(mode="after")
    def validate_patch(self) -> "TenantStorefrontSettingsUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one storefront setting must be provided")
        nullable_fields = {
            "storefront_logo_url",
            "storefront_announcement",
            "storefront_hero_eyebrow",
            "storefront_hero_title",
            "storefront_hero_emphasis",
            "storefront_hero_description",
            "storefront_hero_background_image_url",
            "storefront_button_text",
            "storefront_button_shape",
            "storefront_footer_tagline",
            "storefront_footer_note",
            "storefront_catalog_eyebrow",
            "storefront_catalog_title",
            "storefront_catalog_subtitle",
            "storefront_catalog_background_color",
            "storefront_product_card_background_color",
            "storefront_product_card_radius",
            "storefront_catalog_columns",
            "storefront_footer_background_color",
            "storefront_footer_phone",
            "storefront_footer_location",
            "storefront_footer_instagram_url",
            "storefront_footer_facebook_url",
            "storefront_footer_tiktok_url",
            "storefront_footer_whatsapp_url",
        }
        if any(
            getattr(self, field) is None
            for field in self.model_fields_set
            if field not in nullable_fields
        ):
            raise ValueError("Non-nullable storefront settings cannot be set to null")
        return self


class TenantMembershipCreate(BaseModel):
    user_id: uuid.UUID
    role: TenantMemberRole = TenantMemberRole.STAFF


class TenantMembershipUpdate(BaseModel):
    role: TenantMemberRole | None = None
    is_active: bool | None = None


class TenantMembershipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tenant_id: uuid.UUID
    user_id: uuid.UUID
    role: TenantMemberRole
    is_active: bool
    created_at: datetime


class TenantRequestCreate(BaseModel):
    shop_name: str = Field(min_length=1, max_length=120)
    requested_slug: str = Field(min_length=2, max_length=80)
    message: str | None = Field(default=None, max_length=1000)

    @field_validator("shop_name")
    @classmethod
    def normalize_shop_name(cls, value: str) -> str:
        return _normalize_tenant_name(value)

    @field_validator("requested_slug")
    @classmethod
    def validate_requested_slug(cls, value: str) -> str:
        return _normalize_tenant_slug(value)

    @field_validator("message", mode="before")
    @classmethod
    def normalize_message(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class TenantRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    user_name: str
    user_email: str
    shop_name: str
    requested_slug: str
    message: str | None = None
    status: TenantRequestStatus
    admin_note: str | None = None
    reviewed_by_id: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    tenant_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class AdminTenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=80)
    owner_user_id: uuid.UUID

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _normalize_tenant_name(value)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        return _normalize_tenant_slug(value)


class TenantRequestApprove(BaseModel):
    tenant_name: str = Field(min_length=1, max_length=120)
    tenant_slug: str = Field(min_length=2, max_length=80)
    owner_user_id: uuid.UUID

    @field_validator("tenant_name")
    @classmethod
    def normalize_tenant_name(cls, value: str) -> str:
        return _normalize_tenant_name(value)

    @field_validator("tenant_slug")
    @classmethod
    def validate_tenant_slug(cls, value: str) -> str:
        return _normalize_tenant_slug(value)


class TenantRequestReject(BaseModel):
    admin_note: str | None = Field(default=None, max_length=1000)

    @field_validator("admin_note", mode="before")
    @classmethod
    def normalize_admin_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class TenantRequestApproveResponse(BaseModel):
    request: TenantRequestRead
    tenant: TenantRead


class TenantOwnerAssign(BaseModel):
    user_id: uuid.UUID


class TenantOwnerTransferResponse(BaseModel):
    tenant: TenantRead
    owner: TenantMembershipRead
