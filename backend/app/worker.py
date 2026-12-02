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
    return len(await scheduler.tick_due())


async def startup(ctx: dict[str, Any]) -> None:
    from app.logs import setup_logging

    setup_logging(get_settings().log_level)
    events.mark_worker_process()
    from app import hardening, obs

    hardening.make_non_dumpable()  # agent runs start the subscription CLIs from this process too

    obs.setup(service_name="la-agent-hq-worker")
    from app.runtime import recovery

    try:  # runs this worker was executing when it stopped: fail them so the self-healing retry takes over
        await recovery.recover_interrupted(chat=False, background=True)
    except Exception:  # noqa: BLE001
        log.exception("Recovering interrupted runs failed")
    log.info("worker started")


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    # keep_result=0 so the per-agent job id ("drain:<id>") is free again as soon as a drain finishes.
    functions: ClassVar[list[Any]] = [func(drain_agent, keep_result=0, timeout=get_settings().max_run_minutes * 60 * 6)]
    cron_jobs: ClassVar[list[Any]] = [cron(heartbeat_tick, second=0)]  # every minute
    on_startup = startup
    # Every agent can drain at once, plus room for the per-minute tick (4 used to starve duties: LAUNCH_AUDIT H4).
    max_jobs = get_settings().max_agents + 5
