"""Queueing agent runs. One run at a time per agent; duplicates of an already-queued run are dropped.

RUN_MODE=inline: a per-agent asyncio "drain" task in this process executes queued runs (dev, tests).
RUN_MODE=worker: an arq job `drain_agent(agent_id)` in the worker container does it (job id = one per agent).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Run, RunStatus

log = logging.getLogger(__name__)

_drains: dict[int, asyncio.Task[None]] = {}
_background: set[asyncio.Task[Any]] = set()  # small fire-and-forget jobs (lessons learned, indexing)
_again: set[int] = set()  # agents whose drain must look once more (a run arrived while it was finishing)
_arq_pool: Any = None


async def _arq() -> Any:
    global _arq_pool
    if _arq_pool is None:
        from arq import create_pool
        from arq.connections import RedisSettings

        _arq_pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    return _arq_pool


async def enqueue_run(
    agent_id: int, trigger: str, *, task_id: int | None = None, conversation_id: int | None = None, note: str = "", attempt: int = 1
) -> int | None:
    """Queue a run (skipped if an identical one is already queued or the hourly cap is hit). Returns its id."""
    s = get_settings()
    async with sessionmaker()() as db:
        dup = select(Run.id).where(Run.agent_id == agent_id, Run.status == RunStatus.queued, Run.trigger == trigger, Run.note == note,
                                   Run.task_id.is_(None) if task_id is None else Run.task_id == task_id)  # fmt: skip
        if (await db.execute(dup)).first() is not None:
            return None
        recent = select(func.count()).select_from(Run).where(Run.agent_id == agent_id, Run.trigger != "chat",
                                                             Run.created_at >= utcnow() - timedelta(hours=1))  # fmt: skip
        if (await db.execute(recent)).scalar_one() >= s.max_runs_per_hour:
            log.warning("agent %s hit MAX_RUNS_PER_HOUR=%s; not queueing %s run", agent_id, s.max_runs_per_hour, trigger)
            return None
        run = Run(agent_id=agent_id, trigger=trigger, task_id=task_id, conversation_id=conversation_id, note=note, attempt=attempt)
        db.add(run)
        await db.commit()
        run_id = run.id
    await dispatch(agent_id)
    return run_id


async def dispatch(agent_id: int) -> None:
    """Make sure someone is working through this agent's queued runs."""
    if get_settings().run_mode == "worker":
        await (await _arq()).enqueue_job("drain_agent", agent_id, _job_id=f"drain:{agent_id}")
        return
    task = _drains.get(agent_id)
    if task is None or task.done():
        _drains[agent_id] = asyncio.create_task(drain(agent_id))
    else:
        _again.add(agent_id)


async def drain(agent_id: int) -> None:
    """Execute this agent's queued runs, oldest first, until none are left."""
    from app.runtime.runner import execute_run  # runner imports tools that import this module

    while True:
        _again.discard(agent_id)
        async with sessionmaker()() as db:
            run = (await db.execute(select(Run).where(Run.agent_id == agent_id, Run.status == RunStatus.queued)
                                    .order_by(Run.id).limit(1))).scalars().first()  # fmt: skip
        if run is None:
            if agent_id in _again:  # queued while we were looking; no await between this check and return
                continue
            return
        try:
            await execute_run(run.id)
        except Exception:  # noqa: BLE001 — one broken run must not stop the queue
            log.exception("run %s crashed", run.id)
            from app.runtime import recovery  # local: recovery imports this module

            async with sessionmaker()() as db:
                r = await db.get(Run, run.id, execution_options={"all_companies": True})
                if r is not None and r.status in (RunStatus.queued, RunStatus.running):
                    await recovery.fail_run(db, r, "Internal error while running.")  # self-healing retry + inbox put back
                    await db.commit()


def spawn(coro: Coroutine[Any, Any, Any]) -> None:
    """Run a small background job in this process (kept referenced; tests wait for it in `wait_idle`)."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_finished)


def _finished(task: asyncio.Task[Any]) -> None:
    """Background jobs (lessons, reviews, reports, indexing…) must never fail silently."""
    _background.discard(task)
    if not task.cancelled() and (exc := task.exception()) is not None:
        log.error("background job %s failed", task.get_coro().__qualname__ if task.get_coro() else "?", exc_info=exc)


async def commit_and_wake(db: AsyncSession) -> None:
    """Commit, then queue an inbox run for every agent `notify()` touched, and record lessons for finished tasks."""
    wake: set[int] = db.info.pop("wake", set())
    lessons: set[int] = db.info.pop("lessons", set())
    missions: set[int] = db.info.pop("missions", set())
    reviews: set[int] = db.info.pop("mission_reviews", set())
    changed: set[int] = db.info.pop("agent_changed", set())
    await db.commit()
    if changed:
        from app.services.quality import schedule_auto_check

        for agent_id in sorted(changed):
            schedule_auto_check(agent_id)
    if reviews:
        from app.services.missions import review_step

        for task_id in sorted(reviews):
            spawn(review_step(task_id))
    for agent_id in sorted(wake):
        await enqueue_run(agent_id, "inbox")
    if missions:
        from app.models import Mission

        for mission_id in sorted(missions):
            m = await db.get(Mission, mission_id)
            if m is not None and m.lead_agent_id:
                await enqueue_run(m.lead_agent_id, "mission", note=f"mission:{mission_id}")
    if lessons:
        from app.services.memory import after_task_done  # memory -> gateway -> models; keep this module light

        for task_id in sorted(lessons):
            spawn(after_task_done(task_id))


async def wait_idle(timeout: float = 30.0) -> None:
    """Tests/e2e: wait until every inline drain and background job has finished (including what they queue)."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        pending = [t for t in [*_drains.values(), *_background] if not t.done()]
        if not pending:
            return
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError("agent runs still going")
        await asyncio.wait(pending, timeout=remaining)
