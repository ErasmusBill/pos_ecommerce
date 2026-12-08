import uuid

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.pagination import PaginatedResponse, PaginationParams, paginate
from common.response import CustomResponse
from payments.models import PaymentTransaction
from payments.schema import PaymentTransactionRead


async def get_payment_by_reference(session: AsyncSession, reference: str) -> CustomResponse:
    """Fetch a payment transaction by its unique reference."""
    payment = (
        await session.execute(
            select(PaymentTransaction).where(PaymentTransaction.reference == reference.strip())
        )
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Payment transaction not found"
        )
    return CustomResponse(
        message="Payment transaction retrieved successfully",
        data=PaymentTransactionRead.model_validate(payment),
        status_code=status.HTTP_200_OK,
    )


async def list_sale_payments(session: AsyncSession, sale_id: uuid.UUID, params: PaginationParams) -> CustomResponse:
    """Return paginated payment attempts for a given sale."""
    stmt = (
        select(PaymentTransaction)
        .where(PaymentTransaction.sale_id == sale_id)
        .order_by(PaymentTransaction.created_at.desc())
    )
    page_result = await paginate(session, stmt, params)
    response_data = PaginatedResponse[PaymentTransactionRead](
        items=[PaymentTransactionRead.model_validate(p) for p in page_result.items],
        total=page_result.total,
        page=page_result.page,
        page_size=page_result.page_size,
        pages=page_result.pages,
    )
    return CustomResponse(
        message="Sale payments retrieved successfully",
        data=response_data,
        status_code=status.HTTP_200_OK,
    )
