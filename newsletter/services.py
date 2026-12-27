from datetime import datetime, timezone

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.response import CustomResponse
from newsletter.models import NewsletterSubscriber
from newsletter.schema import NewsletterSubscribeData, NewsletterSubscribeRequest


async def subscribe_to_newsletter(
    session: AsyncSession, data: NewsletterSubscribeRequest
) -> CustomResponse:
    """Upsert or reactivate a newsletter subscription for the active tenant."""
    normalized_email = str(data.email).strip().lower()
    subscriber = (
        await session.execute(
            select(NewsletterSubscriber).where(
                NewsletterSubscriber.email == normalized_email
            )
        )
    ).scalar_one_or_none()

    if subscriber is None:
        subscriber = NewsletterSubscriber(email=normalized_email, is_active=True)
        session.add(subscriber)
    elif not subscriber.is_active:
        subscriber.is_active = True
        subscriber.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
        await session.refresh(subscriber)
    except Exception:
        await session.rollback()
        raise

    return CustomResponse(
        message="Subscribed",
        data=NewsletterSubscribeData(
            email=subscriber.email,
            tenant_id=subscriber.tenant_id,
        ),
        status_code=status.HTTP_200_OK,
    )
