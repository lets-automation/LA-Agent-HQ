"""Routines: recurring (cron, IST) or triggered (webhook / Run now) work. Each firing creates a tracked task for
the routine's agent, so every run has a history (status, result, cost, comments) on the Tasks board."""

from __future__ import annotations

import json
import secrets
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import Agent, AgentStatus, Routine, Task, TaskPriority, TaskStatus
from app.services import tasks as task_svc

OPEN = (TaskStatus.backlog, TaskStatus.todo, TaskStatus.in_progress, TaskStatus.review, TaskStatus.blocked)


class RoutineError(ValueError):
    """Plain-language problem."""


def new_token() -> str:
    return secrets.token_urlsafe(24)


async def fire(db: AsyncSession, routine: Routine, *, trigger: str, payload: Any = None, now: datetime | None = None) -> Task | None:
    """Create this firing's task (caller commits with `commit_and_wake`). None = skipped (still open / no agent)."""
    agent = await db.get(Agent, routine.agent_id) if routine.agent_id else None
    if agent is None or agent.status != AgentStatus.active:
        raise RoutineError(f"{routine.name} has no active agent. Pick one on the routine.")
    if routine.skip_if_open:
        still_open = (await db.execute(select(Task.id).where(Task.routine_id == routine.id, Task.status.in_(OPEN)).limit(1))).first()
        if still_open is not None:
            return None
    when = (now or utcnow()).astimezone()
    extra = ""
    if payload not in (None, {}, ""):
        body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=1)
        extra = f"\n\nTrigger data:\n```\n{body[:6000]}\n```"
    try:
        priority = TaskPriority(routine.priority)
    except ValueError:
        priority = TaskPriority.medium
    task = await task_svc.create_task(
        db, title=f"{routine.name} ({when:%d %b %H:%M})", created_by=f"routine:{routine.id}", assignee_id=agent.id,
        goal_id=routine.goal_id, priority=priority,
        description=f"Routine **{routine.name}** ({trigger}).\n\n{routine.instruction.strip()}{extra}",
    )  # fmt: skip
    task.routine_id = routine.id
    routine.last_fired_at = utcnow()
    return task


def routine_out(r: Routine, *, agent_name: str | None = None, last_task: Task | None = None, runs: int = 0) -> dict[str, Any]:
    return {
        "id": r.id, "name": r.name, "instruction": r.instruction, "agent_id": r.agent_id, "agent_name": agent_name,
        "cron": r.cron, "enabled": r.enabled, "skip_if_open": r.skip_if_open, "priority": r.priority, "goal_id": r.goal_id,
        "webhook": bool(r.webhook_token), "webhook_path": f"/api/routines/hooks/{r.webhook_token}" if r.webhook_token else None,
        "last_fired_at": r.last_fired_at.isoformat() if r.last_fired_at else None, "runs": runs,
        "last_status": last_task.status.value if last_task else None, "last_task_id": last_task.id if last_task else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }  # fmt: skip
