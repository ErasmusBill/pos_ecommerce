import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheDep
from common.pagination import PaginatedResponse, PaginationDep
from common.rate_limit import rate_limit
from common.response import CustomResponse, DataResponse, OptionalDataResponse
from dbconfig.db import get_session
from payments.credentials import encrypt_paystack_secret
from payments.models import TenantPaystackSettings
from payments.schema import (
    PaymentInitiateRequest,
    PaymentTransactionEnvelope,
    PaymentTransactionRead,
    PaymentVerifyRequest,
    TenantPaystackSettingsRead,
    TenantPaystackSettingsUpdate,
)
from payments.selectors import get_payment_by_reference, list_sale_payments
from payments.services import (
    handle_paystack_webhook,
    handle_stripe_webhook,
    initiate_payment,
    verify_paystack_payment,
)
from tenancy.dependencies import require_tenant_context

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(
    prefix="/payments",
    tags=["payments"],
    dependencies=[Depends(require_tenant_context)],
)
paystack_webhook_router = APIRouter(prefix="/payments", tags=["payments"])


@router.get(
    "/paystack/settings",
    response_model=TenantPaystackSettingsRead,
)
async def get_paystack_settings_route(session: SessionDep) -> TenantPaystackSettingsRead:
    config = await session.scalar(select(TenantPaystackSettings))
    if config is None:
        return TenantPaystackSettingsRead(configured=False)
    return TenantPaystackSettingsRead(
        configured=True,
        currency=config.currency,
        callback_url=config.callback_url,
        is_active=config.is_active,
    )


@router.put(
    "/paystack/settings",
    response_model=TenantPaystackSettingsRead,
)
async def update_paystack_settings_route(
    data: TenantPaystackSettingsUpdate,
    session: SessionDep,
) -> TenantPaystackSettingsRead:
    config = await session.scalar(select(TenantPaystackSettings))
    if config is None:
        config = TenantPaystackSettings(
            secret_key_ciphertext=encrypt_paystack_secret(
                data.secret_key.get_secret_value()
            ),
            currency=data.currency,
            callback_url=(
                str(data.callback_url) if data.callback_url is not None else None
            ),
            is_active=True,
        )
        session.add(config)
    else:
        config.secret_key_ciphertext = encrypt_paystack_secret(
            data.secret_key.get_secret_value()
        )
        config.currency = data.currency
        if "callback_url" in data.model_fields_set:
            config.callback_url = (
                str(data.callback_url) if data.callback_url is not None else None
            )
        config.is_active = True
    try:
        await session.commit()
        await session.refresh(config)
    except Exception:
        await session.rollback()
        raise
    return TenantPaystackSettingsRead(
        configured=True,
        currency=config.currency,
        callback_url=config.callback_url,
        is_active=config.is_active,
    )


@router.post(
    "/initiate",
    status_code=status.HTTP_201_CREATED,
    response_model=PaymentTransactionEnvelope,
)
async def initiate_payment_route(data: PaymentInitiateRequest, session: SessionDep) -> CustomResponse:
    return await initiate_payment(session, data)


@router.post(
    "/verify",
    dependencies=[Depends(rate_limit())],
    response_model=PaymentTransactionEnvelope,
)
async def verify_paystack_payment_route(
    data: PaymentVerifyRequest,
    session: SessionDep,
    cache: CacheDep,
) -> CustomResponse:
    return await verify_paystack_payment(session, data.reference, cache)


@paystack_webhook_router.post(
    "/webhooks/paystack",
    response_model=OptionalDataResponse[PaymentTransactionRead],
)
async def paystack_webhook_route(
    request: Request,
    session: SessionDep,
    cache: CacheDep,
    x_paystack_signature: str | None = Header(default=None, alias="X-Paystack-Signature"),
) -> CustomResponse:
    raw_body = await request.body()
    return await handle_paystack_webhook(
        session, raw_body, x_paystack_signature, cache, request
    )


@router.post(
    "/webhooks/stripe",
    response_model=OptionalDataResponse[PaymentTransactionRead],
)
async def stripe_webhook_route(
    request: Request,
    session: SessionDep,
    cache: CacheDep,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
) -> CustomResponse:
    raw_body = await request.body()
    return await handle_stripe_webhook(session, raw_body, stripe_signature, cache)


@router.get(
    "/reference/{reference}",
    response_model=DataResponse[PaymentTransactionRead],
)
async def get_payment_by_reference_route(reference: str, session: SessionDep) -> CustomResponse:
    return await get_payment_by_reference(session, reference)


@router.get(
    "/sale/{sale_id}",
    response_model=DataResponse[PaginatedResponse[PaymentTransactionRead]],
)
async def list_sale_payments_route(sale_id: uuid.UUID, session: SessionDep, pagination: PaginationDep) -> CustomResponse:
    return await list_sale_payments(session, sale_id, pagination)
