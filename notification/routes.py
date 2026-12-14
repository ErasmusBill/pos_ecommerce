import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.response import CustomResponse, DataResponse, MessageResponse
from dbconfig.db import get_session
from notification.schema import NotificationCreate, NotificationRead, UnreadCountRead
from notification.selectors import get_unread_count, list_user_notifications
from notification.services import (
    create_notification,
    delete_notification,
    mark_all_notifications_read,
    mark_notification_read,
)
from tenancy.dependencies import require_tenant_context

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/notifications",
    tags=["notifications"],
    dependencies=[Depends(require_tenant_context)],
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DataResponse[NotificationRead],
)
async def create_notification_route(data: NotificationCreate, session: SessionDep, cache: CacheDep) -> CustomResponse:
    return await create_notification(session, data, cache)


@router.get(
    "",
    response_model=DataResponse[PaginatedResponse[NotificationRead]],
)
async def list_notifications_route(
    session: SessionDep,
    pagination: PaginationDep,
    cache: CacheDep,
    user_id: uuid.UUID = Query(...),
    unread_only: bool = Query(default=False),
) -> CustomResponse:
    return await list_user_notifications(
        session, user_id, pagination, cache=cache, unread_only=unread_only
    )


@router.get(
    "/unread-count",
    response_model=DataResponse[UnreadCountRead],
)
async def get_unread_count_route(session: SessionDep, cache: CacheDep, user_id: uuid.UUID = Query(...)) -> CustomResponse:
    return await get_unread_count(session, user_id, cache)


@router.post("/read-all", response_model=MessageResponse)
async def mark_all_read_route(session: SessionDep, cache: CacheDep, user_id: uuid.UUID = Query(...)) -> CustomResponse:
    return await mark_all_notifications_read(session, user_id, cache)


@router.patch(
    "/{notification_id}/read",
    response_model=DataResponse[NotificationRead],
)
async def mark_read_route(notification_id: uuid.UUID, session: SessionDep, cache: CacheDep, user_id: uuid.UUID = Query(...)) -> CustomResponse:
    return await mark_notification_read(session, notification_id, user_id, cache)


@router.delete("/{notification_id}", response_model=MessageResponse)
async def delete_notification_route(notification_id: uuid.UUID, session: SessionDep, cache: CacheDep, user_id: uuid.UUID = Query(...)) -> CustomResponse:
    return await delete_notification(session, notification_id, user_id, cache)
