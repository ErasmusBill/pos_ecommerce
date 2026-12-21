from typing import Any

from audit.models import PlatformAuditLog
from users.schema import UserRead


def new_audit_log(
    *,
    actor: UserRead | None,
    action: str,
    target_type: str,
    target_id: str | None,
    tenant_id=None,
    tenant_name: str | None = None,
    outcome: str = "success",
    metadata: dict[str, Any] | None = None,
) -> PlatformAuditLog:
    """Build an audit row from explicitly safe, action-specific metadata."""
    return PlatformAuditLog(
        actor_id=actor.id if actor else None,
        actor_display_name=(f"{actor.first_name} {actor.last_name}".strip() if actor else None),
        actor_email=actor.email if actor else None,
        action=action,
        tenant_id=tenant_id,
        tenant_name=tenant_name,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        metadata_json=metadata or {},
    )
