"""Live event bus for the Activity feed and live cards.

`publish()` fans out to in-process subscribers. In worker mode events also go over Redis pub/sub, and the API
process relays them to its own subscribers (`relay_from_redis`), so the browser sees worker activity live.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.config import get_settings
from app.db.base import utcnow
from app.services.redis import get_redis

log = logging.getLogger(__name__)

CHANNEL = "hq:events"
_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
_is_worker = False


def _fan_out(event: dict[str, Any]) -> None:
    for q in list(_subscribers):
        if q.qsize() < 1000:  # a stuck browser tab must not grow memory forever
            q.put_nowait(event)


async def publish(event: dict[str, Any]) -> None:
    """Send an event to every live subscriber (and to the API process when running in the worker)."""
    from app.db.tenancy import current_company

    event = {"ts": utcnow().isoformat(), "company_id": current_company.get(), **event}
    if get_settings().run_mode == "worker" and _is_worker:
        try:
            await get_redis().publish(CHANNEL, json.dumps(event, default=str))
        except Exception:  # noqa: BLE001 — live feed is best-effort; runs are persisted anyway
            log.debug("event publish failed", exc_info=True)
        return
    _fan_out(event)


@asynccontextmanager
async def subscribe() -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    _subscribers.add(q)
    try:
        yield q
    finally:
        _subscribers.discard(q)


def mark_worker_process() -> None:
    """Called by the arq worker at startup: its events must travel via Redis."""
    global _is_worker
    _is_worker = True


async def relay_from_redis() -> None:
    """API process (worker mode): forward worker events from Redis to local subscribers. Runs forever."""
    from app.services.redis import new_pubsub_client

    while True:
        pubsub = None
        try:
            pubsub = new_pubsub_client().pubsub()
            await pubsub.subscribe(CHANNEL)
            async for msg in pubsub.listen():
                if msg.get("type") == "message":
                    _fan_out(json.loads(msg["data"]))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — reconnect after Redis hiccups
            log.warning("event relay lost Redis; retrying in 5 s")
            await asyncio.sleep(5)
        finally:
            if pubsub is not None:  # don't leak a connection per reconnect
                with contextlib.suppress(Exception):
                    await pubsub.aclose()
