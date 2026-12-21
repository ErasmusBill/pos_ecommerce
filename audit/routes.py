import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from audit.models import PlatformAuditLog
from audit.schema import AuditLogRead
from common.pagination import PaginatedResponse, PaginationDep, paginate
from dbconfig.db import get_session
from users.dependencies import require_superuser
from users.schema import UserRead

router = APIRouter(prefix="/admin", tags=["admin"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]
PlatformAdminDep = Annotated[UserRead, Depends(require_superuser)]


@router.get("/audit-logs", response_model=PaginatedResponse[AuditLogRead])
async def list_audit_logs_route(
    session: SessionDep,
    pagination: PaginationDep,
    _: PlatformAdminDep,
    tenant_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    action: str | None = Query(default=None, max_length=120),
    outcome: str | None = Query(default=None, max_length=24),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> PaginatedResponse[AuditLogRead]:
    stmt = select(PlatformAuditLog).order_by(PlatformAuditLog.created_at.desc())
    if tenant_id is not None:
        stmt = stmt.where(PlatformAuditLog.tenant_id == tenant_id)
    if actor_id is not None:
        stmt = stmt.where(PlatformAuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(PlatformAuditLog.action == action)
    if outcome:
        stmt = stmt.where(PlatformAuditLog.outcome == outcome)
    if date_from is not None:
        stmt = stmt.where(PlatformAuditLog.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(PlatformAuditLog.created_at <= date_to)
    result = await paginate(session, stmt, pagination)
    return PaginatedResponse[AuditLogRead](
        items=[
            AuditLogRead(
                id=row.id,
                timestamp=row.created_at,
                actor_id=row.actor_id,
                actor_display_name=row.actor_display_name,
                actor_email=row.actor_email,
                action=row.action,
                tenant_id=row.tenant_id,
                tenant_name=row.tenant_name,
                target_type=row.target_type,
                target_id=row.target_id,
                outcome=row.outcome,
                metadata=row.metadata_json,
            )
            for row in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        pages=result.pages,
    )
