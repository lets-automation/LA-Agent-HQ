"""Shared Redis client (queue + pub/sub)."""

from __future__ import annotations

import logging

from redis.asyncio import Redis

from app.config import get_settings

log = logging.getLogger(__name__)
_redis: Redis | None = None


def get_redis() -> Redis:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(get_settings().redis_url, decode_responses=True, socket_connect_timeout=2)
    return _redis


def set_redis(client: Redis | None) -> None:
    """Swap the client (tests)."""
    global _redis
    _redis = client


async def ping_redis() -> bool:
    try:
        return bool(await get_redis().ping())
    except Exception as exc:  # noqa: BLE001
        log.debug("redis ping failed: %s", exc)
        return False
