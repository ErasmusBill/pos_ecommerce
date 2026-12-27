from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from common.pagination import PaginatedResponse, PaginationDep
from common.rate_limit import rate_limit
from common.response import CustomResponse, DataResponse
from dbconfig.db import get_session
from newsletter.schema import (
    NewsletterSubscribeData,
    NewsletterSubscribeRequest,
    NewsletterSubscriberRead,
)
from newsletter.selectors import list_newsletter_subscribers
from newsletter.services import subscribe_to_newsletter
from tenancy.dependencies import require_tenant_context

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/newsletter",
    tags=["newsletter"],
    dependencies=[Depends(require_tenant_context)],
)


@router.post(
    "/subscribe",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
    openapi_extra={"security": [{}, {"HTTPBearer": []}]},
    response_model=DataResponse[NewsletterSubscribeData],
)
async def subscribe_newsletter_route(
    data: NewsletterSubscribeRequest,
    session: SessionDep,
) -> CustomResponse:
    """Public storefront endpoint to subscribe an email to the tenant's newsletter."""
    return await subscribe_to_newsletter(session, data)


@router.get(
    "/subscribers",
    response_model=DataResponse[PaginatedResponse[NewsletterSubscriberRead]],
)
async def list_newsletter_subscribers_route(
    session: SessionDep,
    pagination: PaginationDep,
    search: str | None = Query(default=None, description="Filter subscribers by email"),
    is_active: bool | None = Query(default=None),
) -> CustomResponse:
    """Staff/owner endpoint to list newsletter subscribers for the active tenant."""
    return await list_newsletter_subscribers(
        session, pagination, search=search, is_active=is_active
    )
