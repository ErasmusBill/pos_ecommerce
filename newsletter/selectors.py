from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from newsletter.models import NewsletterSubscriber
from newsletter.schema import NewsletterSubscriberRead


async def list_newsletter_subscribers(
    session: AsyncSession,
    params: PaginationParams,
    search: str | None = None,
    is_active: bool | None = None,
) -> CustomResponse:
    """Return paginated newsletter subscribers for the active tenant."""
    stmt = select(NewsletterSubscriber).order_by(NewsletterSubscriber.created_at.desc())
    if search:
        stmt = stmt.where(NewsletterSubscriber.email.ilike(f"%{search.strip().lower()}%"))
    if is_active is not None:
        stmt = stmt.where(NewsletterSubscriber.is_active == is_active)

    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[NewsletterSubscriberRead](
        items=[NewsletterSubscriberRead.model_validate(sub) for sub in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )
    return CustomResponse(
        message="Newsletter subscribers retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )
