import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from inventory.models import Category
from sales.models import SaleItem
from sales.selectors import invalidate_sale_cache
from services.models import Service
from services.schema import ServiceCreate, ServiceRead, ServiceUpdate
from services.selectors import invalidate_service_cache


async def _ensure_category_exists(session: AsyncSession, category_id: uuid.UUID) -> None:
    if (
        await session.execute(select(Category.id).where(Category.id == category_id))
    ).scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
        )


async def _get_service_or_404(session: AsyncSession, service_id: uuid.UUID) -> Service:
    stmt = (
        select(Service)
        .options(selectinload(Service.category))
        .where(Service.id == service_id)
    )
    service = (await session.execute(stmt)).scalar_one_or_none()
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Service not found"
        )
    return service


async def create_service(
    session: AsyncSession, data: ServiceCreate, cache: CacheBackend | None = None
) -> CustomResponse:
    """Create a service offering and invalidate service list caches."""
    if data.category_id is not None:
        await _ensure_category_exists(session, data.category_id)

    existing = (
        await session.execute(select(Service.id).where(Service.name == data.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A service with this name already exists",
        )

    service = Service(**data.model_dump())
    try:
        session.add(service)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A service with this name already exists",
        ) from exc
    except Exception:
        await session.rollback()
        raise

    await invalidate_service_cache(cache)
    created = await _get_service_or_404(session, service.id)
    return CustomResponse(
        message="Service created successfully",
        data=ServiceRead.model_validate(created),
        status_code=status.HTTP_201_CREATED,
    )


async def update_service(
    session: AsyncSession,
    service_id: uuid.UUID,
    data: ServiceUpdate,
    cache: CacheBackend | None = None,
) -> CustomResponse:
    """Partially update a service and invalidate single-item and list caches."""
    service = await _get_service_or_404(session, service_id)
    updates = data.model_dump(exclude_unset=True)

    if "category_id" in updates and updates["category_id"] is not None:
        await _ensure_category_exists(session, updates["category_id"])

    if "name" in updates and updates["name"] != service.name:
        existing = (
            await session.execute(
                select(Service.id).where(
                    Service.name == updates["name"],
                    Service.id != service_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A service with this name already exists",
            )

    for field, value in updates.items():
        setattr(service, field, value)
    service.updated_at = datetime.now(timezone.utc)

    try:
        await session.commit()
        await session.refresh(service)
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A service with this name already exists",
        ) from exc
    except Exception:
        await session.rollback()
        raise

    await invalidate_service_cache(cache, service_id)
    updated = await _get_service_or_404(session, service_id)
    return CustomResponse(
        message="Service updated successfully",
        data=ServiceRead.model_validate(updated),
        status_code=status.HTTP_200_OK,
    )


async def delete_service(
    session: AsyncSession, service_id: uuid.UUID, cache: CacheBackend | None = None
) -> CustomResponse:
    """Delete a service, detaching any historical sale items while preserving sales records."""
    service = await _get_service_or_404(session, service_id)

    try:
        # Detach service_id on historical sale items so receipts & revenue stay intact
        await session.execute(
            update(SaleItem)
            .where(SaleItem.service_id == service_id)
            .values(service_id=None)
        )
        await session.delete(service)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_service_cache(cache, service_id)
    await invalidate_sale_cache(cache)
    return CustomResponse(
        message="Service deleted successfully",
        status_code=status.HTTP_200_OK,
    )
