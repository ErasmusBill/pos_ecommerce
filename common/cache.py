import time
from typing import Annotated, Protocol

from fastapi import Depends
from redis.asyncio import Redis

from config import settings


class CacheBackend(Protocol):
    """Minimal async cache interface compatible with redis.asyncio.Redis."""

    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, ex: int | None = None) -> None: ...

    async def delete(self, *keys: str) -> None: ...

    async def incr(self, key: str) -> int: ...

    async def expire(self, key: str, seconds: int) -> None: ...


class InMemoryCache:
    """TTL-aware in-memory cache for local development and tests."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    async def get(self, key: str) -> str | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if expires_at is not None and time.monotonic() >= expires_at:
            self._store.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        expires_at = (time.monotonic() + ex) if ex is not None else None
        self._store[key] = (value, expires_at)

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self._store.pop(key, None)

    async def incr(self, key: str) -> int:
        raw = await self.get(key)
        next_val = (int(raw) if raw is not None else 0) + 1
        entry = self._store.get(key)
        expires_at = entry[1] if entry is not None else None
        self._store[key] = (str(next_val), expires_at)
        return next_val

    async def expire(self, key: str, seconds: int) -> None:
        entry = self._store.get(key)
        if entry is not None:
            self._store[key] = (entry[0], time.monotonic() + seconds)


# Shared async Redis client for caching and single-use tokens.
redis_client: Redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)


async def get_cache() -> CacheBackend:
    """FastAPI dependency returning the active Redis cache backend."""
    return redis_client


async def close_cache() -> None:
    """Close the shared Redis connection pool on app shutdown."""
    await redis_client.aclose()


CacheDep = Annotated[CacheBackend, Depends(get_cache)]
