"""Background worker (arq): `arq app.worker.WorkerSettings`.

Phase 0: a heartbeat tick that runs every minute and does nothing yet.
Phase 4 fills `heartbeat_tick` with the scheduler (skip idle agents, enqueue runs).
"""

from __future__ import annotations

import logging
from typing import Any

from arq import cron
from arq.connections import RedisSettings

from app.config import get_settings

log = logging.getLogger("worker")


async def heartbeat_tick(ctx: dict[str, Any]) -> int:
    """Every minute: find agents with due heartbeats and work to do (Phase 4). Returns runs enqueued."""
    log.debug("heartbeat tick")
    return 0


async def startup(ctx: dict[str, Any]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.info("worker started")


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    functions: list[Any] = []
    cron_jobs = [cron(heartbeat_tick, second=0)]  # every minute
    on_startup = startup
    max_jobs = 4
