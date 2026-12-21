import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class AuditLogRead(BaseModel):
    id: uuid.UUID
    timestamp: datetime
    actor_id: uuid.UUID | None
    actor_display_name: str | None
    actor_email: str | None
    action: str
    tenant_id: uuid.UUID | None
    tenant_name: str | None
    target_type: str
    target_id: str | None
    outcome: str
    metadata: dict[str, Any]
