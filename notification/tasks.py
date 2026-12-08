import logging

import resend

from common.celery_app import celery_app
from config import settings

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    name="notification.send_notification_email",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def send_notification_email_task(self, email: str, subject: str, message: str) -> None:
    """Send a transactional notification email via Resend with exponential backoff."""
    if not settings.RESEND_API_KEY:
        logger.info("RESEND_API_KEY not set; skipping notification email to %s (%s)", email, subject)
        return

    resend.api_key = settings.RESEND_API_KEY
    resend.Emails.send(
        {
            "from": settings.EMAIL_FROM,
            "to": [email],
            "subject": subject,
            "html": f"<p>{message}</p>",
        }
    )
