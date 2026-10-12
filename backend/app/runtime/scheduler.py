"""Heartbeats: every minute, wake agents whose schedule is due — but only if they have work.

- A due duty (scheduled job) always queues a `duty` run: the duty itself is the work.
- A due heartbeat queues a `heartbeat` run only when the agent has unread inbox items or open assigned tasks.
  Otherwise nothing is queued and no model call is made (idle = free).
- Agents with queued-but-unclaimed runs are re-dispatched (covers a worker restart).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import select

from app.config import get_settings
from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, Company, InboxItem, Run, RunStatus, Task, TaskStatus
from app.runtime.queue import dispatch, enqueue_run
from app.services.redis import get_redis

log = logging.getLogger(__name__)

last_tick: datetime | None = None  # this process's most recent tick (health dashboard)


def is_due(expr: str | None, minute: datetime) -> bool:
    """True if a 5-field cron expression fires in this (IST) minute."""
    if not expr:
        return False
    try:
        return bool(croniter.match(expr, minute))
    except (ValueError, KeyError):
        log.warning("invalid cron %r ignored", expr)
        return False


async def has_work(agent_id: int) -> bool:
    async with sessionmaker()() as db:
        inbox = await db.execute(select(InboxItem.id).where(InboxItem.agent_id == agent_id, InboxItem.read.is_(False)).limit(1))
        if inbox.first() is not None:
            return True
        open_task = await db.execute(select(Task.id).where(Task.assignee_agent_id == agent_id,
                                                           Task.status.in_((TaskStatus.todo, TaskStatus.in_progress))).limit(1))  # fmt: skip
        return open_task.first() is not None


async def tick(now: datetime | None = None) -> list[int]:
    """One scheduler pass for the current minute. Returns ids of the runs it queued."""
    global last_tick
    tz = ZoneInfo(get_settings().timezone)
    minute = (now or datetime.now(tz)).astimezone(tz).replace(second=0, microsecond=0)
    last_tick = datetime.now(tz)
    if get_settings().run_mode == "worker":  # shared stamp, so the API process can see the worker is alive
        try:
            await get_redis().set("hq:scheduler:last_tick", last_tick.isoformat(), ex=3600)
        except Exception:  # noqa: BLE001 — the health dashboard will show it as stale
            log.warning("could not stamp the scheduler tick in Redis")
    async with sessionmaker()() as db:
        company = (await db.execute(select(Company))).scalars().first()
        if company is None or company.paused:
            return []
        agents = (await db.execute(select(Agent).where(Agent.status == AgentStatus.active).order_by(Agent.id))).scalars().all()
        stale = {r for (r,) in (await db.execute(select(Run.agent_id).where(Run.status == RunStatus.queued).distinct())).all()}

    queued: list[int] = []
    for agent in agents:
        for duty in agent.duties or []:
            if is_due(duty.get("cron"), minute):
                run_id = await enqueue_run(agent.id, "duty", note=f"{duty.get('name', 'Duty')}: {duty.get('instruction', '')}")
                if run_id:
                    queued.append(run_id)
        if is_due(agent.heartbeat_cron, minute):
            if await has_work(agent.id):
                run_id = await enqueue_run(agent.id, "heartbeat")
                if run_id:
                    queued.append(run_id)
            else:
                log.debug("heartbeat: %s idle, skipped (no model call)", agent.name)
    for agent_id in stale:
        await dispatch(agent_id)
    if queued:
        log.info("heartbeat %s: queued %d run(s)", minute.strftime("%H:%M"), len(queued))
    return queued


async def run_forever() -> None:
    """Inline mode: tick at the start of every minute inside the API process."""
    while True:
        now = datetime.now()
        await asyncio.sleep(60 - now.second - now.microsecond / 1e6 + 0.5)
        try:
            await tick()
        except Exception:  # noqa: BLE001 — never let one bad tick stop the scheduler
            log.exception("heartbeat tick failed")
