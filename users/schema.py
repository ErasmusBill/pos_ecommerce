import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class PermissionBase(BaseModel):
    """Shared fields for Permission schemas."""

    name: str
    description: str | None = None


class PermissionCreate(PermissionBase):
    """Schema for creating a permission."""


class PermissionRead(PermissionBase):
    """Schema for returning a permission."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID


class RoleBase(BaseModel):
    """Shared fields for Role schemas."""

    name: str
    description: str | None = None


class RoleCreate(RoleBase):
    """Schema for creating a role."""

    permission_ids: list[uuid.UUID] = Field(default_factory=list)


class RoleRead(RoleBase):
    """Schema for returning a role with its permissions."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    permissions: list[PermissionRead] = Field(default_factory=list)


class ProfileUpdate(BaseModel):
    """Schema for partially updating user profile information."""

    bio: str | None = None
    avatar_url: str | None = None
    avatar_blurhash: str | None = None
    avatar_thumbnail: str | None = None


class ProfileRead(ProfileUpdate):
    """Schema for returning a user's profile."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID


class UserBase(BaseModel):
    """Shared public fields for User schemas."""

    first_name: str
    last_name: str
    email: EmailStr


class UserCreate(UserBase):
    """Schema for registering a user; activation is reserved for superadmins."""

    password: str = Field(min_length=8)
    is_active: bool | None = Field(
        default=None,
        description="Superusers may set true to activate the account and verify its email immediately.",
    )


class UserUpdate(BaseModel):
    """Schema for partially updating a user."""

    first_name: str | None = None
    last_name: str | None = None
    email: EmailStr | None = None
    is_active: bool | None = None

    @field_validator("first_name", "last_name", "email")
    @classmethod
    def reject_empty_text(cls, value):
        if value is not None and not str(value).strip():
            raise ValueError("User fields cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_patch(self) -> "UserUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one user field must be provided")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("User fields cannot be set to null")
        return self


class UserStatusUpdate(BaseModel):
    is_active: bool


class UserTenantMembershipRead(BaseModel):
    """Summary of an active tenant membership for a user."""

    tenant_id: uuid.UUID
    name: str
    slug: str
    role: str
    is_active: bool


class UserRead(UserBase):
    """Schema for returning a user without exposing hashed_password."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    is_active: bool
    is_email_verified: bool
    is_superuser: bool
    created_at: datetime
    updated_at: datetime
    profile: ProfileRead | None = None
    roles: list[RoleRead] = Field(default_factory=list)
    tenant_memberships: list[UserTenantMembershipRead] = Field(default_factory=list)


class UserStatusResponse(BaseModel):
    message: str
    data: UserRead


class ChangePasswordRequest(BaseModel):
    """Schema for changing a user's password."""

    current_password: str
    new_password: str = Field(min_length=8)


class PasswordResetRequest(BaseModel):
    """Schema for requesting a password reset email."""

    email: EmailStr


class PasswordResetConfirm(BaseModel):
    """Schema for confirming a password reset with a token."""

    token: str
    new_password: str = Field(min_length=8)


class AccountActivationConfirm(BaseModel):
    """Schema for activating a user account with a token."""

    token: str


class ResendActivationRequest(BaseModel):
    """Schema for requesting a new account activation email."""

    email: EmailStr


class LoginRequest(BaseModel):
    """Credentials payload for JWT login."""

    email: EmailStr
    password: str
    tenant_id: uuid.UUID | None = None


class RefreshTokenRequest(BaseModel):
    """Payload for rotating a refresh token."""

    refresh_token: str


class LogoutRequest(BaseModel):
    """Optional refresh token to revoke on logout."""

    refresh_token: str | None = None


class TokenResponse(BaseModel):
    """JWT access + refresh token pair returned on login/refresh."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    tenant_id: uuid.UUID | None = None
    tenant_role: str | None = None
    tenant_memberships: list[UserTenantMembershipRead] = Field(default_factory=list)
    user: UserRead


class TokenResponseEnvelope(BaseModel):
    message: str
    data: TokenResponse

