"""Background worker (arq): `arq app.worker.WorkerSettings`.

- `drain_agent(agent_id)`: executes an agent's queued runs (enqueued by the API in RUN_MODE=worker).
- `heartbeat_tick` (cron, every minute): wakes agents whose heartbeat/duties are due and have work.
"""

from __future__ import annotations

import logging
import time
from typing import Any, ClassVar

from arq import cron, func
from arq.connections import RedisSettings

from app.config import get_settings
from app.runtime import events, scheduler
from app.runtime.queue import drain

log = logging.getLogger("worker")


async def drain_agent(ctx: dict[str, Any], agent_id: int) -> None:
    await drain(agent_id)


async def heartbeat_tick(ctx: dict[str, Any]) -> int:
    """Every minute: wake agents whose heartbeat/duties are due and who have work. Returns runs queued."""
    # One tick per minute even if two workers run (or arq retries the cron job).
    if not await ctx["redis"].set(f"hq:tick:{int(time.time() // 60)}", "1", nx=True, ex=120):
        return 0
    return len(await scheduler.tick())


async def startup(ctx: dict[str, Any]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    events.mark_worker_process()
    log.info("worker started")


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    # keep_result=0 so the per-agent job id ("drain:<id>") is free again as soon as a drain finishes.
    functions: ClassVar[list[Any]] = [func(drain_agent, keep_result=0, timeout=get_settings().max_run_minutes * 60 * 6)]
    cron_jobs: ClassVar[list[Any]] = [cron(heartbeat_tick, second=0)]  # every minute
    on_startup = startup
    max_jobs = 4
