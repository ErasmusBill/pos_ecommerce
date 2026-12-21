import uuid
from typing import Optional

from sqlmodel import Field, Relationship, SQLModel

from common.models import BaseDBModel


class UserRoleLink(SQLModel, table=True):
    """Association table linking users and roles (many-to-many)."""

    __tablename__ = "user_role_links"

    # Composite primary key prevents duplicate user-role assignments.
    user_id: uuid.UUID = Field(foreign_key="users.id", primary_key=True)
    role_id: uuid.UUID = Field(foreign_key="roles.id", primary_key=True)

    def __repr__(self) -> str:
        return f"<UserRoleLink(user_id={self.user_id}, role_id={self.role_id})>"


class RolePermissionLink(SQLModel, table=True):
    """Association table linking roles and permissions (many-to-many)."""

    __tablename__ = "role_permission_links"

    # Composite primary key prevents duplicate role-permission assignments.
    role_id: uuid.UUID = Field(foreign_key="roles.id", primary_key=True)
    permission_id: uuid.UUID = Field(foreign_key="permissions.id", primary_key=True)

    def __repr__(self) -> str:
        return f"<RolePermissionLink(role_id={self.role_id}, permission_id={self.permission_id})>"


class User(BaseDBModel, table=True):
    """Application user account."""

    __tablename__ = "users"

    first_name: str = Field(index=True)
    last_name: str = Field(index=True)
    email: str = Field(index=True, unique=True)
    hashed_password: str
    is_active: bool = Field(default=False)
    is_email_verified: bool = Field(default=False)
    is_superuser: bool = Field(default=False)
    auth_version: int = Field(default=0, nullable=False)

    # One-to-one: uselist=False returns a single Profile | None instead of a list.
    profile: Optional["Profile"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"uselist": False, "cascade": "all, delete-orphan"},
    )
    # Many-to-many: uses UserRoleLink as the join table.
    roles: list["Role"] = Relationship(
        back_populates="users",
        link_model=UserRoleLink,
    )

    def __repr__(self) -> str:
        return f"<User(id={self.id}, email={self.email}, is_active={self.is_active}, is_superuser={self.is_superuser})>"


class Profile(BaseDBModel, table=True):
    """Extended profile details linked 1:1 to a User."""

    __tablename__ = "profiles"

    # unique=True enforces the one-to-one constraint at the database level.
    user_id: uuid.UUID = Field(foreign_key="users.id", unique=True)
    bio: str | None = None
    avatar_url: str | None = None
    avatar_blurhash: str | None = None
    avatar_thumbnail: str | None = None

    user: User = Relationship(back_populates="profile")

    def __repr__(self) -> str:
        return f"<Profile(id={self.id}, user_id={self.user_id}, bio={self.bio})>"


class Role(BaseDBModel, table=True):
    """User role for role-based access control (RBAC)."""

    __tablename__ = "roles"

    name: str = Field(index=True, unique=True)
    description: str | None = None

    # Many-to-many: users assigned to this role.
    users: list["User"] = Relationship(
        back_populates="roles",
        link_model=UserRoleLink,
    )
    # Many-to-many: permissions granted by this role.
    permissions: list["Permission"] = Relationship(
        back_populates="roles",
        link_model=RolePermissionLink,
    )

    def __repr__(self) -> str:
        return f"<Role(id={self.id}, name={self.name})>"


class Permission(BaseDBModel, table=True):
    """Granular permission for access control (e.g. 'inventory:write')."""

    __tablename__ = "permissions"

    name: str = Field(index=True, unique=True)
    description: str | None = None

    # Many-to-many: roles that include this permission.
    roles: list["Role"] = Relationship(
        back_populates="permissions",
        link_model=RolePermissionLink,
    )

    def __repr__(self) -> str:
        return f"<Permission(id={self.id}, name={self.name})>"
