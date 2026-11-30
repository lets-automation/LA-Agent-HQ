"""Heartbeats: every minute, wake agents whose schedule is due — but only if they have work.

- A due duty (scheduled job) always queues a `duty` run: the duty itself is the work.
- A due heartbeat queues a `heartbeat` run only when the agent has unread inbox items or open assigned tasks.
  Otherwise nothing is queued and no model call is made (idle = free).
- Agents with queued-but-unclaimed runs are re-dispatched (covers a worker restart).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import select

from app.config import get_settings
from app.db import tenancy
from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, Company, InboxItem, Routine, Run, RunStatus, Task, TaskStatus
from app.runtime.queue import commit_and_wake, dispatch, enqueue_run
from app.services import engines, outreach
from app.services import routines as routine_svc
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
        await tenancy.primary_id(db)
        companies = list((await db.execute(select(Company).order_by(Company.id))).scalars())
    queued: list[int] = []
    for company in companies:  # each company's work runs inside that company's scope (db.tenancy)
        if company.paused:
            continue
        with tenancy.use_company(company.id):
            queued += await _tick_company(company, minute)
    if queued:
        log.info("heartbeat %s: queued %d run(s)", minute.strftime("%H:%M"), len(queued))
    return queued


async def _tick_company(company: Company, minute: datetime) -> list[int]:
    async with sessionmaker()() as db:
        agents = (await db.execute(select(Agent).where(Agent.status == AgentStatus.active).order_by(Agent.id))).scalars().all()
        stale = {r for (r,) in (await db.execute(select(Run.agent_id).where(Run.status == RunStatus.queued).distinct())).all()}

    # Plan-limit guard: refresh the ChatGPT plan's usage every 10 min when it's in play, then decide.
    guard = engines.guard_settings(company)
    if minute.minute % 10 == 0 and "codex-cli" in (engines.active_engine(company), *guard["fallback"]):
        with contextlib.suppress(Exception):
            await engines.engine_status("codex-cli", refresh=True)
    route = await engines.route(company)
    if route["hold"] or route["warn"] or route["fallback"]:
        with contextlib.suppress(Exception):
            await engines.plan_alerts(route)
    if route["hold"]:  # no usable fallback and the plan is nearly out: scheduled work waits, chats still run
        log.info("heartbeat %s: holding scheduled work (%s at %.0f%%)", minute.strftime("%H:%M"), route["active"], route["used_percent"])
        agents = []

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
    if not route["hold"]:  # follow-ups and routines are scheduled work too: they wait while the plan is held
        with contextlib.suppress(Exception):
            await outreach.dispatch_due_followups()
        queued_tasks = await _fire_routines(minute)
        if queued_tasks:
            log.info("routines %s: created %d task(s)", minute.strftime("%H:%M"), len(queued_tasks))
    for agent_id in stale:
        await dispatch(agent_id)
    return queued


async def _fire_routines(minute: datetime) -> list[int]:
    """Due cron routines -> one tracked task each (skipped while the previous one is still open)."""
    created: list[int] = []
    async with sessionmaker()() as db:
        due = [r for r in (await db.execute(select(Routine).where(Routine.enabled.is_(True), Routine.cron.is_not(None)))).scalars()
               if is_due(r.cron, minute)]  # fmt: skip
        for r in due:
            try:
                task = await routine_svc.fire(db, r, trigger="schedule", now=minute)
            except routine_svc.RoutineError as exc:
                log.warning("routine %s not fired: %s", r.name, exc)
                continue
            if task is not None:
                created.append(task.id)
        if due:
            await commit_and_wake(db)
    return created


async def run_forever() -> None:
    """Inline mode: tick at the start of every minute inside the API process."""
    while True:
        now = datetime.now()
        await asyncio.sleep(60 - now.second - now.microsecond / 1e6 + 0.5)
        try:
            await tick()
        except Exception:  # noqa: BLE001 — never let one bad tick stop the scheduler
            log.exception("heartbeat tick failed")
