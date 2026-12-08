import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.pagination import PaginationDep
from common.response import CustomResponse
from dbconfig.db import get_session
from payments.schema import PaymentInitiateRequest
from payments.selectors import get_payment_by_reference, list_sale_payments
from payments.services import (
    handle_paystack_webhook,
    handle_stripe_webhook,
    initiate_payment,
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post("/initiate", status_code=status.HTTP_201_CREATED)
async def initiate_payment_route(data: PaymentInitiateRequest, session: SessionDep) -> CustomResponse:
    return await initiate_payment(session, data)


@router.post("/webhooks/paystack")
async def paystack_webhook_route(
    request: Request,
    session: SessionDep,
    cache: CacheDep,
    x_paystack_signature: str | None = Header(default=None, alias="X-Paystack-Signature"),
) -> CustomResponse:
    raw_body = await request.body()
    return await handle_paystack_webhook(session, raw_body, x_paystack_signature, cache)


@router.post("/webhooks/stripe")
async def stripe_webhook_route(
    request: Request,
    session: SessionDep,
    cache: CacheDep,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
) -> CustomResponse:
    raw_body = await request.body()
    return await handle_stripe_webhook(session, raw_body, stripe_signature, cache)


@router.get("/reference/{reference}")
async def get_payment_by_reference_route(reference: str, session: SessionDep) -> CustomResponse:
    return await get_payment_by_reference(session, reference)


@router.get("/sale/{sale_id}")
async def list_sale_payments_route(sale_id: uuid.UUID, session: SessionDep, pagination: PaginationDep) -> CustomResponse:
    return await list_sale_payments(session, sale_id, pagination)
