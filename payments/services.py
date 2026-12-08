import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from common.utils import generate_receipt_number
from config import settings
from payments.models import PaymentProvider, PaymentStatus, PaymentTransaction
from payments.schema import PaymentInitiateRequest, PaymentTransactionRead
from sales.models import Sale, SaleStatus
from sales.selectors import invalidate_sale_cache


async def initiate_payment(session: AsyncSession, data: PaymentInitiateRequest) -> CustomResponse:
    """Create an idempotent PaymentTransaction for a Sale."""
    idem_key = (data.idempotency_key or f"{data.sale_id}:{data.provider.value}").strip()
    existing = (
        await session.execute(
            select(PaymentTransaction).where(PaymentTransaction.idempotency_key == idem_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return CustomResponse(
            message="Payment transaction already initiated",
            data=PaymentTransactionRead.model_validate(existing),
            status_code=status.HTTP_200_OK,
        )

    sale = (
        await session.execute(select(Sale).where(Sale.id == data.sale_id))
    ).scalar_one_or_none()
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sale not found")
    if sale.status in (SaleStatus.CANCELLED, SaleStatus.REFUNDED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot pay for a {sale.status.value} sale",
        )

    payment = PaymentTransaction(
        sale_id=sale.id,
        provider=data.provider,
        reference=generate_receipt_number(prefix="PAY"),
        idempotency_key=idem_key,
        amount=sale.total_amount,
        currency=data.currency.upper(),
        status=PaymentStatus.PENDING,
    )

    try:
        session.add(payment)
        await session.commit()
        await session.refresh(payment)
    except Exception:
        await session.rollback()
        raise

    return CustomResponse(
        message="Payment initiated successfully",
        data=PaymentTransactionRead.model_validate(payment),
        status_code=status.HTTP_201_CREATED,
    )


async def _mark_payment_succeeded(session: AsyncSession, reference: str, raw_event: str, cache: CacheBackend | None) -> CustomResponse:
    """Idempotently mark PaymentTransaction SUCCESS and its PENDING Sale COMPLETED."""
    payment = (
        await session.execute(
            select(PaymentTransaction).where(PaymentTransaction.reference == reference)
        )
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Payment reference not found"
        )

    if payment.status == PaymentStatus.SUCCESS:
        return CustomResponse(
            message="Webhook already processed (idempotent)",
            data=PaymentTransactionRead.model_validate(payment),
            status_code=status.HTTP_200_OK,
        )

    sale = (
        await session.execute(select(Sale).where(Sale.id == payment.sale_id))
    ).scalar_one_or_none()
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Linked sale not found")

    now = datetime.now(timezone.utc)
    payment.status = PaymentStatus.SUCCESS
    payment.paid_at = now
    payment.raw_event = raw_event
    payment.updated_at = now

    if sale.status == SaleStatus.PENDING:
        sale.status = SaleStatus.COMPLETED
        sale.amount_paid = payment.amount
        sale.updated_at = now

    try:
        await session.commit()
        await session.refresh(payment)
    except Exception:
        await session.rollback()
        raise

    await invalidate_sale_cache(cache, sale.id, receipt_number=sale.receipt_number)
    return CustomResponse(
        message="Payment confirmed and sale completed",
        data=PaymentTransactionRead.model_validate(payment),
        status_code=status.HTTP_200_OK,
    )


async def handle_paystack_webhook(session: AsyncSession, raw_body: bytes, signature: str | None, cache: CacheBackend | None = None) -> CustomResponse:
    """Verify Paystack HMAC-SHA512 signature and process charge.success."""
    if not settings.PAYSTACK_SECRET_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Paystack webhook secret is not configured",
        )
    expected_sig = hmac.new(
        settings.PAYSTACK_SECRET_KEY.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()
    if not signature or not hmac.compare_digest(expected_sig, signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Paystack signature"
        )

    payload = json.loads(raw_body.decode("utf-8"))
    if payload.get("event") != "charge.success":
        return CustomResponse(message="Event ignored", status_code=status.HTTP_200_OK)

    reference = payload.get("data", {}).get("reference")
    if not reference:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing reference")

    return await _mark_payment_succeeded(session, reference, raw_body.decode("utf-8"), cache)


def _verify_stripe_signature(raw_body: bytes, sig_header: str | None, secret: str) -> None:
    if not sig_header:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing Stripe signature")
    parts: dict[str, str] = {}
    for item in sig_header.split(","):
        if "=" in item:
            k, v = item.split("=", maxsplit=1)
            parts[k.strip()] = v.strip()
    timestamp = parts.get("t")
    v1 = parts.get("v1")
    if not timestamp or not v1:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed Stripe signature")

    signed_payload = f"{timestamp}.{raw_body.decode('utf-8')}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, v1):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Stripe signature")


async def handle_stripe_webhook(session: AsyncSession, raw_body: bytes, sig_header: str | None, cache: CacheBackend | None = None) -> CustomResponse:
    """Verify Stripe HMAC-SHA256 signature and process payment_intent.succeeded."""
    if not settings.STRIPE_WEBHOOK_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stripe webhook secret is not configured",
        )
    _verify_stripe_signature(raw_body, sig_header, settings.STRIPE_WEBHOOK_SECRET)

    payload = json.loads(raw_body.decode("utf-8"))
    if payload.get("type") not in ("payment_intent.succeeded", "checkout.session.completed"):
        return CustomResponse(message="Event ignored", status_code=status.HTTP_200_OK)

    obj = payload.get("data", {}).get("object", {})
    reference = obj.get("metadata", {}).get("reference") or obj.get("client_reference_id")
    if not reference:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing payment reference")

    return await _mark_payment_succeeded(session, reference, raw_body.decode("utf-8"), cache)
