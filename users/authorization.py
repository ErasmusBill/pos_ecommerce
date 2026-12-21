"""Platform-level authorization helpers."""

from typing import Any

SUPERADMIN_ROLE_NAME = "superadmin"


def is_superadmin(user: Any) -> bool:
    """Return whether a user has platform-wide system administrator access.

    ``is_superuser`` remains supported for existing accounts and integrations;
    the built-in ``superadmin`` RBAC role is the explicit role going forward.
    """
    if getattr(user, "is_superuser", False):
        return True
    return any(
        getattr(role, "name", None) == SUPERADMIN_ROLE_NAME
        for role in (getattr(user, "roles", None) or [])
    )
