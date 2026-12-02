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
        # A stuck Redis must not hang requests or the scheduler: short timeouts + a periodic health check.
        _redis = Redis.from_url(get_settings().redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=5,
                                health_check_interval=30)  # fmt: skip
    return _redis


def new_pubsub_client() -> Redis:
    """A separate client for long blocking pub/sub reads (a read timeout would break `listen()`); tests swap
    `get_redis` for a fake, so follow it when it isn't the real client."""
    if _redis is not None and not isinstance(_redis, Redis):
        return _redis
    return Redis.from_url(get_settings().redis_url, decode_responses=True, socket_connect_timeout=2, health_check_interval=30)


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
