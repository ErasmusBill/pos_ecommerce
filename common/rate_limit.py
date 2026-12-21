from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, status

from common.cache import CacheDep
from config import settings


def _get_client_ip(request: Request) -> str:
    """Resolve client IP, honoring X-Forwarded-For behind reverse proxies."""
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        first_ip = forwarded_for.split(",", maxsplit=1)[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


def rate_limit(
    max_requests: int | None = None,
    window_seconds: int | None = None,
) -> Callable[..., Coroutine[Any, Any, None]]:
    """Redis-backed fixed-window rate limiter dependency per client IP and route."""
    limit = max_requests if max_requests is not None else settings.RATE_LIMIT_REQUESTS
    window = window_seconds if window_seconds is not None else settings.RATE_LIMIT_WINDOW_SECONDS

    async def _limiter(request: Request, cache: CacheDep) -> None:
        client_ip = _get_client_ip(request)
        key = f"ratelimit:{request.url.path}:{client_ip}"
        count = await cache.incr(key)
        if count == 1:
            await cache.expire(key, window)
        if count > limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={
                    "Retry-After": str(window),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

    return _limiter
