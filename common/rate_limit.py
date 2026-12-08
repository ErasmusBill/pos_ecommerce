from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, status

from common.cache import CacheDep
from config import settings


def rate_limit(
    max_requests: int | None = None,
    window_seconds: int | None = None,
) -> Callable[..., Coroutine[Any, Any, None]]:
    """Redis-backed fixed-window rate limiter dependency per client IP and route."""
    limit = max_requests if max_requests is not None else settings.RATE_LIMIT_REQUESTS
    window = window_seconds if window_seconds is not None else settings.RATE_LIMIT_WINDOW_SECONDS

    async def _limiter(request: Request, cache: CacheDep) -> None:
        client_ip = request.client.host if request.client else "unknown"
        key = f"ratelimit:{request.url.path}:{client_ip}"
        count = await cache.incr(key)
        if count == 1:
            await cache.expire(key, window)
        if count > limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
            )

    return _limiter
