import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
from fastapi import HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from config import settings
from payments.credentials import decrypt_paystack_secret
from payments.models import (
    PaymentProvider,
    PaymentStatus,
    PaymentTransaction,
    TenantPaystackSettings,
)
from payments.schema import PaymentInitiateRequest, PaymentTransactionRead
from sales.models import Sale, SaleStatus
from sales.selectors import invalidate_sale_cache
from tenancy.models import Tenant
from users.models import User

PAYSTACK_CURRENCY_MINOR_UNITS = {
    "GHS": 100,
    "NGN": 100,
    "ZAR": 100,
    "USD": 100,
}


class PaystackInitializationError(Exception):
    pass


class PaystackVerificationError(Exception):
    pass


def _minor_units(amount: Decimal, currency: str) -> int:
    divisor = PAYSTACK_CURRENCY_MINOR_UNITS.get(currency)
    if divisor is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Paystack does not support configured currency {currency}",
        )
    minor_amount = amount * divisor
    if minor_amount != minor_amount.to_integral_value():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sale amount has precision unsupported by the tenant currency",
        )
    return int(minor_amount)


async def _initialize_paystack_transaction(
    *,
    secret_key: str,
    amount: int,
    currency: str,
    email: str,
    reference: str,
    callback_url: str | None = None,
) -> tuple[str, str]:
    try:
        body: dict[str, Any] = {
            "email": email,
            "amount": amount,
            "currency": currency,
            "reference": reference,
        }
        if callback_url is not None:
            body["callback_url"] = callback_url
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                "https://api.paystack.co/transaction/initialize",
                headers={"Authorization": f"Bearer {secret_key}"},
                json=body,
            )
            response.raise_for_status()
            payload: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PaystackInitializationError from exc

    if not isinstance(payload, dict) or payload.get("status") is not True:
        raise PaystackInitializationError
    data = payload.get("data")
    if (
        not isinstance(data, dict)
        or data.get("reference") != reference
        or not isinstance(data.get("authorization_url"), str)
        or not isinstance(data.get("access_code"), str)
    ):
        raise PaystackInitializationError
    return data["authorization_url"], data["access_code"]


async def initiate_payment(
    session: AsyncSession, data: PaymentInitiateRequest
) -> CustomResponse:
    """Create an idempotent PaymentTransaction for a Sale."""
    idem_key = (data.idempotency_key or f"{data.sale_id}:{data.provider.value}").strip()
    existing = (
        await session.execute(
            select(PaymentTransaction).where(PaymentTransaction.idempotency_key == idem_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        if (
            existing.provider == PaymentProvider.PAYSTACK
            and existing.authorization_url is None
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The previous Paystack initialization did not complete; use a new idempotency key",
            )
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

    paystack_settings: TenantPaystackSettings | None = None
    secret_key: str | None = None
    if data.provider == PaymentProvider.PAYSTACK:
        paystack_settings = await session.scalar(select(TenantPaystackSettings))
        if paystack_settings is None or not paystack_settings.is_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This tenant has not configured Paystack",
            )
        currency = paystack_settings.currency
        if data.currency is not None and data.currency.upper() != currency:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Payment currency must match the tenant's configured currency",
            )
        secret_key = decrypt_paystack_secret(
            paystack_settings.secret_key_ciphertext
        )
        customer_email = data.customer_email
        if sale.customer_id is not None:
            customer = await session.get(User, sale.customer_id)
            if customer is not None:
                customer_email = customer.email
        if customer_email is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="customer_email is required for a guest sale",
            )
        paystack_amount = _minor_units(sale.total_amount, currency)
    else:
        tenant_id = session.info.get("tenant_id")
        tenant = await session.get(Tenant, tenant_id) if tenant_id is not None else None
        currency = (data.currency or (tenant.storefront_currency if tenant else "USD")).upper()
        customer_email = None
        paystack_amount = 0

    payment = PaymentTransaction(
        sale_id=sale.id,
        provider=data.provider,
        reference=f"PAY-{uuid.uuid4().hex.upper()}",
        idempotency_key=idem_key,
        amount=sale.total_amount,
        currency=currency,
        status=PaymentStatus.PENDING,
    )

    try:
        session.add(payment)
        await session.commit()
        await session.refresh(payment)
    except Exception:
        await session.rollback()
        raise

    if data.provider == PaymentProvider.PAYSTACK:
        try:
            authorization_url, access_code = await _initialize_paystack_transaction(
                secret_key=secret_key,
                amount=paystack_amount,
                currency=currency,
                email=str(customer_email),
                reference=payment.reference,
                callback_url=(
                    str(paystack_settings.callback_url)
                    if paystack_settings.callback_url is not None
                    else None
                ),
            )
        except PaystackInitializationError as exc:
            payment.status = PaymentStatus.FAILED
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Paystack transaction initialization failed",
            ) from exc
        payment.authorization_url = authorization_url
        payment.access_code = access_code
        try:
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


async def _verify_paystack_transaction(
    *, secret_key: str, reference: str
) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"https://api.paystack.co/transaction/verify/{reference}",
                headers={"Authorization": f"Bearer {secret_key}"},
            )
            response.raise_for_status()
            payload: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PaystackVerificationError from exc

    if not isinstance(payload, dict) or payload.get("status") is not True:
        raise PaystackVerificationError
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("reference") != reference:
        raise PaystackVerificationError
    return data


async def verify_paystack_payment(
    session: AsyncSession,
    reference: str,
    cache: CacheBackend | None = None,
) -> CustomResponse:
    """Verify a browser-returned reference with Paystack before updating a sale."""
    payment = await session.scalar(
        select(PaymentTransaction).where(
            PaymentTransaction.reference == reference.strip(),
            PaymentTransaction.provider == PaymentProvider.PAYSTACK,
        )
    )
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Paystack payment reference not found",
        )
    if payment.status == PaymentStatus.SUCCESS:
        return CustomResponse(
            message="Payment was already verified",
            data=PaymentTransactionRead.model_validate(payment),
            status_code=status.HTTP_200_OK,
        )
    if payment.status == PaymentStatus.REFUNDED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A refunded payment cannot be verified again",
        )

    config = await session.scalar(select(TenantPaystackSettings))
    if config is None or not config.is_active:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tenant Paystack configuration is unavailable",
        )
    secret_key = decrypt_paystack_secret(config.secret_key_ciphertext)
    try:
        verified = await _verify_paystack_transaction(
            secret_key=secret_key,
            reference=payment.reference,
        )
    except PaystackVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Paystack transaction verification failed",
        ) from exc

    provider_status = verified.get("status")
    if provider_status == "success":
        amount = verified.get("amount")
        currency = verified.get("currency")
        if (
            isinstance(amount, bool)
            or not isinstance(amount, int)
            or amount != _minor_units(payment.amount, payment.currency)
            or not isinstance(currency, str)
            or currency.upper() != payment.currency
        ):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Paystack verified amount or currency does not match the transaction",
            )
        return await _mark_payment_succeeded(
            session,
            payment.reference,
            json.dumps(verified),
            cache,
        )

    if provider_status in {"failed", "abandoned"}:
        payment.status = PaymentStatus.FAILED
        payment.raw_event = json.dumps(verified)
        try:
            await session.commit()
            await session.refresh(payment)
        except Exception:
            await session.rollback()
            raise
        return CustomResponse(
            message="Paystack reports that the payment did not succeed",
            data=PaymentTransactionRead.model_validate(payment),
            status_code=status.HTTP_200_OK,
        )

    return CustomResponse(
        message="Paystack payment is not complete",
        data=PaymentTransactionRead.model_validate(payment),
        status_code=status.HTTP_200_OK,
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


async def handle_paystack_webhook(
    session: AsyncSession,
    raw_body: bytes,
    signature: str | None,
    cache: CacheBackend | None = None,
    request: Request | None = None,
) -> CustomResponse:
    """Resolve the tenant by reference, verify its signature, then process the event."""
    try:
        payload: Any = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Paystack webhook payload",
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Paystack webhook payload",
        )

    event_data = payload["data"]
    reference = event_data.get("reference")
    if not isinstance(reference, str) or not reference:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing payment reference",
        )

    payment = await session.scalar(
        select(PaymentTransaction)
        .where(
            PaymentTransaction.reference == reference,
            PaymentTransaction.provider == PaymentProvider.PAYSTACK,
        )
        .execution_options(skip_tenant_scope=True)
    )
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Paystack payment reference not found",
        )

    tenant_id = payment.tenant_id
    session.info["tenant_id"] = tenant_id
    if request is not None:
        request.state.tenant_id = tenant_id
    try:
        config = await session.scalar(select(TenantPaystackSettings))
        if config is None or not config.is_active:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Tenant Paystack configuration is unavailable",
            )
        secret_key = decrypt_paystack_secret(config.secret_key_ciphertext)
        expected_sig = hmac.new(
            secret_key.encode("utf-8"),
            raw_body,
            hashlib.sha512,
        ).hexdigest()
        if not signature or not hmac.compare_digest(expected_sig, signature):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Paystack signature",
            )

        if payload.get("event") != "charge.success":
            return CustomResponse(
                message="Event ignored",
                status_code=status.HTTP_200_OK,
            )

        amount = event_data.get("amount")
        currency = event_data.get("currency")
        if (
            isinstance(amount, bool)
            or not isinstance(amount, int)
            or amount != _minor_units(payment.amount, payment.currency)
            or not isinstance(currency, str)
            or currency.upper() != payment.currency
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Paystack payment amount or currency does not match the transaction",
            )

        return await _mark_payment_succeeded(
            session,
            reference,
            raw_body.decode("utf-8"),
            cache,
        )
    finally:
        session.info.pop("tenant_id", None)
        if request is not None and hasattr(request.state, "tenant_id"):
            delattr(request.state, "tenant_id")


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
