"""Heartbeats: every minute, wake agents whose schedule is due — but only if they have work.

- A due duty (scheduled job) always queues a `duty` run: the duty itself is the work.
- A due heartbeat queues a `heartbeat` run only when the agent has unread inbox items or open assigned tasks.
  Otherwise nothing is queued and no model call is made (idle = free).
- Agents with queued-but-unclaimed runs are re-dispatched (covers a worker restart).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import select

from app.config import get_settings
from app.db import tenancy
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.llm import gateway
from app.models import Agent, AgentStatus, Company, InboxItem, Routine, Run, RunStatus, Task, TaskStatus
from app.runtime import recovery
from app.runtime.queue import commit_and_wake, dispatch, enqueue_run
from app.services import engines, outreach
from app.services import routines as routine_svc
from app.services import watchers as watchers_svc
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
    # Close anything a crash/restart/job timeout left "running" or "streaming" for longer than a run can last.
    try:
        await recovery.recover_interrupted(chat=True, background=True, older_than_minutes=2 * get_settings().max_run_minutes + 10)
    except Exception:  # noqa: BLE001 — never stop the heartbeat
        log.exception("stale-work sweep failed")
    queued: list[int] = []
    for company in companies:  # each company's work runs inside that company's scope (db.tenancy)
        if company.paused:
            continue
        try:
            with tenancy.use_company(company.id):
                queued += await _tick_company(company, minute)
        except Exception:  # noqa: BLE001 — one company's problem must not stop the others
            log.exception("scheduler tick failed for company %s", company.id)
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
        await _step("ChatGPT plan usage", engines.engine_status("codex-cli", refresh=True))
    route = await engines.route(company)
    if route["hold"] or route["warn"] or route["fallback"]:
        await _step("plan alerts", engines.plan_alerts(route))
    if route["hold"]:  # no usable fallback and the plan is nearly out: scheduled work waits, chats still run
        log.info("heartbeat %s: holding scheduled work (%s at %.0f%%)", minute.strftime("%H:%M"), route["active"], route["used_percent"])
        agents = []
    elif company.monthly_budget_usd > 0 and await gateway.spent_this_month() >= company.monthly_budget_usd:
        # Budget used up: heartbeats/duties would only be refused (and pile up failed runs); they resume when it's raised.
        log.info("heartbeat %s: budget used up, scheduled work waits", minute.strftime("%H:%M"))
        agents = []

    queued: list[int] = []
    for agent in agents:
        for duty in agent.duties or []:
            if is_due(duty.get("cron"), minute):
                run_id = await enqueue_run(agent.id, "duty", note=f"{duty.get('name', 'Duty')}: {duty.get('instruction', '')}")
                if run_id:
                    queued.append(run_id)
        if is_due(agent.heartbeat_cron, minute) and (agent.heartbeat_checklist or "").strip():
            # A standing checklist is a due duty: the agent wakes even with an empty inbox (Board's choice).
            run_id = await enqueue_run(agent.id, "duty", note=f"Heartbeat checklist (go through each item; act or note why not):\n{agent.heartbeat_checklist.strip()}")
            if run_id:
                queued.append(run_id)
        elif is_due(agent.heartbeat_cron, minute):
            if await has_work(agent.id):
                run_id = await enqueue_run(agent.id, "heartbeat")
                if run_id:
                    queued.append(run_id)
            else:
                log.debug("heartbeat: %s idle, skipped (no model call)", agent.name)
    if not route["hold"]:  # follow-ups and routines are scheduled work too: they wait while the plan is held
        await _step("follow-ups", outreach.dispatch_due_followups())
        queued_tasks = await _step("routines", _fire_routines(minute)) or []
        if queued_tasks:
            log.info("routines %s: created %d task(s)", minute.strftime("%H:%M"), len(queued_tasks))
    queued += await _step("run retries", _retry_failed_runs()) or []  # retries run even while work is held (owed work)
    await _step("watchers", watchers_svc.run_due())  # page/feed watchers (no AI call)
    await _step("missions", _advance_missions())
    for agent_id in stale:
        await dispatch(agent_id)
    return queued


async def _advance_missions() -> None:
    """Re-check running missions (no AI call). Two steps finishing at the same moment can each see the other still
    active, so neither starts the next step; this catches it within a minute."""
    from app.models import Mission
    from app.services import missions

    async with sessionmaker()() as db:
        ids = [mid for (mid,) in (await db.execute(select(Mission.id).where(Mission.status == "running"))).all()]
        for mid in ids:
            await missions.advance(db, mid)
        if ids:
            await commit_and_wake(db)


async def _step(name: str, coro: Any) -> Any:
    """One scheduler step: a failure is logged (never silent) and never stops the other steps."""
    try:
        return await coro
    except Exception:  # noqa: BLE001
        log.exception("scheduler step '%s' failed", name)
        return None


async def _retry_failed_runs() -> list[int]:
    """Self-healing: failed runs whose retry time has come are queued again (same agent, task and note)."""
    queued: list[int] = []
    async with sessionmaker()() as db:
        due = list((await db.execute(select(Run).where(Run.status == RunStatus.failed, Run.retry_at.is_not(None), Run.retry_at <= utcnow())
                                     .order_by(Run.id).limit(20))).scalars())  # fmt: skip
        jobs = [(r.agent_id, r.trigger, r.task_id, r.conversation_id, r.note, r.attempt + 1) for r in due]
        for r in due:
            r.retry_at = None
        await db.commit()
    for agent_id, trigger, task_id, conversation_id, note, attempt in jobs:
        run_id = await enqueue_run(agent_id, trigger, task_id=task_id, conversation_id=conversation_id, note=note, attempt=attempt)
        if run_id:
            queued.append(run_id)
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


MAX_CATCH_UP_MINUTES = 15
_last_minute: datetime | None = None  # inline mode; worker mode keeps it in Redis (shared, survives restarts)
LAST_MINUTE_KEY = "hq:scheduler:last_minute"


async def _get_last_minute() -> datetime | None:
    if get_settings().run_mode != "worker":
        return _last_minute
    try:
        raw = await get_redis().get(LAST_MINUTE_KEY)
    except Exception:  # noqa: BLE001
        return _last_minute
    if raw:
        try:
            return datetime.fromisoformat(raw.decode() if isinstance(raw, bytes) else raw)
        except ValueError:
            return None
    return None


async def _set_last_minute(minute: datetime) -> None:
    global _last_minute
    _last_minute = minute
    if get_settings().run_mode == "worker":
        try:
            await get_redis().set(LAST_MINUTE_KEY, minute.isoformat(), ex=86400)
        except Exception:  # noqa: BLE001
            log.warning("could not store the last scheduler minute in Redis")


async def tick_due(now: datetime | None = None) -> list[int]:
    """Tick every minute since the last one that ran, so a late or skipped tick (busy worker, restart) doesn't
    silently skip a duty that was due then (e.g. the 21:00 Board brief). At most MAX_CATCH_UP_MINUTES back."""
    tz = ZoneInfo(get_settings().timezone)
    current = (now or datetime.now(tz)).astimezone(tz).replace(second=0, microsecond=0)
    last = await _get_last_minute()
    if last is None or last >= current:
        minutes = [current] if last is None or last < current else []
    else:
        gap = int((current - last).total_seconds() // 60)
        minutes = [current - timedelta(minutes=i) for i in range(min(gap, MAX_CATCH_UP_MINUTES) - 1, -1, -1)]
        if gap > 1:
            log.warning("scheduler catching up %d missed minute(s) since %s", len(minutes) - 1, last.strftime("%H:%M"))
    queued: list[int] = []
    for minute in minutes:
        queued += await tick(minute)
        await _set_last_minute(minute)
    return queued


async def run_forever() -> None:
    """Inline mode: tick at the start of every minute inside the API process."""
    while True:
        now = datetime.now()
        await asyncio.sleep(60 - now.second - now.microsecond / 1e6 + 0.5)
        try:
            await tick_due()
        except Exception:  # noqa: BLE001 — never let one bad tick stop the scheduler
            log.exception("heartbeat tick failed")
