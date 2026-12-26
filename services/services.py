import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from common.cache import CacheBackend
from common.response import CustomResponse
from services.models import Service
from services.schema import ServiceCreate, ServiceRead, ServiceUpdate
from services.selectors import invalidate_service_cache


async def _get_service_or_404(session: AsyncSession, service_id: uuid.UUID) -> Service:
    service = (
        await session.execute(select(Service).where(Service.id == service_id))
    ).scalar_one_or_none()
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Service not found"
        )
    return service


async def create_service(
    session: AsyncSession, data: ServiceCreate, cache: CacheBackend | None = None
) -> CustomResponse:
    """Create a service offering and invalidate service list caches."""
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

    await invalidate_service_cache(cache)
    return CustomResponse(
        message="Service created successfully",
        data=ServiceRead.model_validate(service),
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
    return CustomResponse(
        message="Service updated successfully",
        data=ServiceRead.model_validate(service),
        status_code=status.HTTP_200_OK,
    )


async def delete_service(
    session: AsyncSession, service_id: uuid.UUID, cache: CacheBackend | None = None
) -> CustomResponse:
    """Delete a service and invalidate single-item and list caches."""
    service = await _get_service_or_404(session, service_id)

    try:
        await session.delete(service)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_service_cache(cache, service_id)
    return CustomResponse(
        message="Service deleted successfully",
        status_code=status.HTTP_200_OK,
    )
