import math
from typing import Annotated, Generic, TypeVar

from fastapi import Depends, Query
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

T = TypeVar("T")


class PaginationParams:
    """Query parameters for page-based pagination."""

    def __init__(
        self,
        page: int = Query(default=1, ge=1, description="Page number (1-indexed)"),
        page_size: int = Query(
            default=20, ge=1, le=100, description="Number of items per page"
        ),
    ) -> None:
        self.page = page
        self.page_size = page_size

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


PaginationDep = Annotated[PaginationParams, Depends()]


class PaginatedResponse(BaseModel, Generic[T]):
    """Standard paginated response envelope."""

    items: list[T]
    total: int
    page: int
    page_size: int
    pages: int


async def paginate(
    session: AsyncSession,
    statement: Select[tuple[T]],
    params: PaginationParams,
) -> PaginatedResponse[T]:
    """Execute a SQLModel/SQLAlchemy select statement with pagination."""
    count_stmt = select(func.count()).select_from(statement.subquery())
    total = (await session.execute(count_stmt)).scalar_one()

    paginated_stmt = statement.offset(params.offset).limit(params.page_size)
    items = list((await session.execute(paginated_stmt)).scalars().all())

    pages = math.ceil(total / params.page_size) if total > 0 else 0

    return PaginatedResponse(
        items=items,
        total=total,
        page=params.page,
        page_size=params.page_size,
        pages=pages,
    )
