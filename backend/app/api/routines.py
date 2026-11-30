"""Routines API: CRUD, Run now, run history, and the webhook trigger."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db import tenancy
from app.db.session import get_db
from app.models import Agent, Routine, Task, User
from app.runtime.queue import commit_and_wake
from app.services import ratelimit
from app.services import routines as svc
from app.services.agents import AgentRuleError, validate_cron

router = APIRouter(prefix="/api/routines", tags=["routines"])
HOOK_PER_MIN = 30


class RoutineIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    instruction: str = Field(min_length=5, max_length=10_000)
    agent_id: int
    cron: str | None = Field(default=None, max_length=100)
    webhook: bool = False
    enabled: bool = True
    skip_if_open: bool = True
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    goal_id: int | None = None


class RoutinePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    instruction: str | None = Field(default=None, min_length=5, max_length=10_000)
    agent_id: int | None = None
    cron: str | None = Field(default=None, max_length=100)
    webhook: bool | None = None
    regenerate_webhook: bool = False
    enabled: bool | None = None
    skip_if_open: bool | None = None
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    goal_id: int | None = None


async def _out(db: AsyncSession, r: Routine) -> dict[str, Any]:
    agent = await db.get(Agent, r.agent_id) if r.agent_id else None
    last = (await db.execute(select(Task).where(Task.routine_id == r.id).order_by(Task.id.desc()).limit(1))).scalars().first()
    runs = (await db.execute(select(func.count()).select_from(Task).where(Task.routine_id == r.id))).scalar_one()
    return svc.routine_out(r, agent_name=agent.name if agent else None, last_task=last, runs=runs)


async def _get(db: AsyncSession, routine_id: int) -> Routine:
    r = await db.get(Routine, routine_id)
    if r is None:
        raise HTTPException(404, "Routine not found.")
    return r


async def _check_agent(db: AsyncSession, agent_id: int) -> None:
    if await db.get(Agent, agent_id) is None:
        raise HTTPException(400, "That agent doesn't exist.")


def _cron(expr: str | None) -> str | None:
    try:
        return validate_cron(expr.strip() if expr else None)
    except AgentRuleError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("")
async def list_routines(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return [await _out(db, r) for r in (await db.execute(select(Routine).order_by(Routine.id))).scalars()]


@router.post("", status_code=201)
async def create(body: RoutineIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _check_agent(db, body.agent_id)
    r = Routine(name=body.name.strip(), instruction=body.instruction.strip(), agent_id=body.agent_id, cron=_cron(body.cron),
                webhook_token=svc.new_token() if body.webhook else None, enabled=body.enabled, skip_if_open=body.skip_if_open,
                priority=body.priority, goal_id=body.goal_id, created_by=f"user:{admin.id}")  # fmt: skip
    db.add(r)
    await db.commit()
    return await _out(db, r)


@router.patch("/{routine_id}")
async def update(routine_id: int, body: RoutinePatch, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    r = await _get(db, routine_id)
    changes = body.model_dump(exclude_unset=True)
    if "agent_id" in changes and changes["agent_id"] is not None:
        await _check_agent(db, changes["agent_id"])
    if "cron" in changes:
        changes["cron"] = _cron(changes["cron"])
    webhook, regen = changes.pop("webhook", None), changes.pop("regenerate_webhook", False)
    if webhook is False:
        r.webhook_token = None
    elif (webhook and not r.webhook_token) or (regen and r.webhook_token):
        r.webhook_token = svc.new_token()
    for k, v in changes.items():
        setattr(r, k, v.strip() if isinstance(v, str) and k in ("name", "instruction") else v)
    await db.commit()
    return await _out(db, r)


@router.delete("/{routine_id}", status_code=204)
async def delete(routine_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    await db.delete(await _get(db, routine_id))  # its past tasks stay (routine_id -> NULL)
    await db.commit()


@router.post("/{routine_id}/run")
async def run_now(routine_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    r = await _get(db, routine_id)
    try:
        task = await svc.fire(db, r, trigger="run now")
    except svc.RoutineError as exc:
        raise HTTPException(400, str(exc)) from exc
    if task is None:
        raise HTTPException(409, "The last run is still open. Finish or close it first (or turn off 'skip if open').")
    task_id = task.id
    await commit_and_wake(db)
    return {"task_id": task_id}


@router.get("/{routine_id}/runs")
async def runs(routine_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    await _get(db, routine_id)
    rows = (await db.execute(select(Task).where(Task.routine_id == routine_id).order_by(Task.id.desc()).limit(100))).scalars()
    return [{"id": t.id, "title": t.title, "status": t.status.value, "result_summary": (t.result_summary or "")[:300],
             "created_at": t.created_at.isoformat() if t.created_at else None,
             "updated_at": t.updated_at.isoformat() if t.updated_at else None} for t in rows]  # fmt: skip


@router.post("/hooks/{token}")
async def hook(token: str, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Trigger a routine from outside (Zapier, a form, a cron service). The URL itself is the secret."""
    await ratelimit.enforce(f"routine-hook:{token[:12]}", HOOK_PER_MIN, 60, "Too many triggers. Slow down.")
    r = (await db.execute(select(Routine).where(Routine.webhook_token == token).execution_options(all_companies=True))).scalars().first()
    if r is None or not token:
        raise HTTPException(404, "Unknown trigger.")
    tenancy.set_company(r.company_id)  # the routine's company does the work
    if not r.enabled:
        raise HTTPException(409, "This routine is turned off.")
    raw = await request.body()
    payload: Any = None
    if raw:
        try:
            payload = await request.json()
        except ValueError:
            payload = raw[:6000].decode("utf-8", "replace")
    try:
        task = await svc.fire(db, r, trigger="webhook", payload=payload)
    except svc.RoutineError as exc:
        raise HTTPException(400, str(exc)) from exc
    task_id = task.id if task else None
    await commit_and_wake(db)
    return {"ok": True, "task_id": task_id, "skipped": task_id is None}
