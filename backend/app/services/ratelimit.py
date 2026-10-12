"""Fixed-window rate limits.

Worker mode (several processes): counters live in Redis so every API process shares them. If Redis fails, we
count in-process and skip Redis for 30 s (a slow Redis must never slow every request). Inline mode (one process,
often no Redis at all): in-process counters only.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict

from fastapi import HTTPException, Request

from app.config import get_settings
from app.services.redis import get_redis

log = logging.getLogger(__name__)

REDIS_RETRY_S = 30
_local: dict[str, tuple[int, int]] = defaultdict(lambda: (0, 0))  # key -> (window, count)
_redis_down_until = 0.0


async def hit(key: str, limit: int, window_s: int) -> bool:
    """Count one hit; True if `key` is now over `limit` within the current window."""
    global _redis_down_until
    window = int(time.time() // window_s)
    if get_settings().run_mode == "worker" and time.monotonic() >= _redis_down_until:
        rkey = f"hq:rl:{key}:{window}"
        try:
            redis = get_redis()
            count = int(await redis.incr(rkey))
            if count == 1:
                await redis.expire(rkey, window_s + 5)
            return count > limit
        except Exception:  # noqa: BLE001 — degrade to per-process counting, never block users
            log.warning("rate limiter: Redis unavailable, counting in-process for %ss", REDIS_RETRY_S)
            _redis_down_until = time.monotonic() + REDIS_RETRY_S
    w, c = _local[key]
    count = c + 1 if w == window else 1
    _local[key] = (window, count)
    return count > limit


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


async def enforce(key: str, limit: int, window_s: int, message: str) -> None:
    """Raise 429 with a plain-language message when over the limit."""
    if await hit(key, limit, window_s):
        raise HTTPException(status_code=429, detail=message, headers={"Retry-After": str(window_s)})


def reset_local() -> None:
    """Tests: forget in-process counters and the Redis circuit breaker."""
    global _redis_down_until
    _local.clear()
    _redis_down_until = 0.0
