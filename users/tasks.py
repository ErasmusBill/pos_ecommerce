import logging

import resend

from common.celery_app import celery_app
from config import settings

logger = logging.getLogger(__name__)


def _send_email_via_resend(to_email: str, subject: str, html: str) -> None:
    """Send transactional email via Resend, or log in dev when RESEND_API_KEY is unset."""
    if not settings.RESEND_API_KEY:
        logger.info("RESEND_API_KEY not set; skipping live send to %s (%s)", to_email, subject)
        return

    resend.api_key = settings.RESEND_API_KEY
    resend.Emails.send(
        {
            "from": settings.EMAIL_FROM,
            "to": [to_email],
            "subject": subject,
            "html": html,
        }
    )


@celery_app.task(
    bind=True,
    name="users.send_password_reset_email",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def send_password_reset_email_task(self, email: str, raw_token: str) -> None:
    """Send a password reset email via Resend with exponential backoff retries."""
    reset_url = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?token={raw_token}"
    html = (
        f"<p>You requested a password reset for {settings.APP_NAME}.</p>"
        f'<p><a href="{reset_url}">Reset your password</a> (expires in 15 minutes).</p>'
    )
    _send_email_via_resend(email, f"Reset your {settings.APP_NAME} password", html)


@celery_app.task(
    bind=True,
    name="users.send_activation_email",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def send_activation_email_task(self, email: str, raw_token: str) -> None:
    """Send an account activation email via Resend with exponential backoff retries."""
    activate_url = f"{settings.FRONTEND_URL.rstrip('/')}/activate?token={raw_token}"
    html = (
        f"<p>Welcome to {settings.APP_NAME}!</p>"
        f'<p><a href="{activate_url}">Activate your account</a> (expires in 24 hours).</p>'
    )
    _send_email_via_resend(email, f"Activate your {settings.APP_NAME} account", html)
