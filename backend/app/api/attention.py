"""Needs attention: everything that's stuck and won't fix itself (Activity page)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Agent, Approval, ApprovalStatus, DocStatus, KnowledgeDoc, Run, RunStatus, Task, TaskStatus, User
from app.runtime.queue import enqueue_run

router = APIRouter(prefix="/api", tags=["attention"])
STUCK_QUEUED = timedelta(minutes=30)
LOOKBACK = timedelta(days=3)


def _iso(dt: Any) -> str | None:
    return dt.isoformat() if dt else None


@router.get("/attention")
async def attention(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await collect(db)


async def collect(db: AsyncSession) -> dict[str, Any]:
    """Everything stuck that won't fix itself. Shared by the Activity page and the Today home page."""
    now = utcnow()
    names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    failed = list((await db.execute(select(Run).where(Run.status == RunStatus.failed, Run.retry_at.is_(None), Run.trigger != "chat",
                                                      Run.created_at >= now - LOOKBACK).order_by(Run.id.desc()).limit(50))).scalars())  # fmt: skip
    # Drop failures that a later successful run of the same agent+task already made up for.
    ok_after = {(r.agent_id, r.task_id) for r in (await db.execute(select(Run).where(Run.status == RunStatus.succeeded,
                                                                                    Run.created_at >= now - LOOKBACK))).scalars()
                if any(f.agent_id == r.agent_id and f.task_id == r.task_id and r.id > f.id for f in failed)}  # fmt: skip
    runs = [{"id": r.id, "agent": names.get(r.agent_id), "agent_id": r.agent_id, "trigger": r.trigger, "task_id": r.task_id,
             "attempt": r.attempt, "error": (r.error or "")[:300], "at": _iso(r.finished_at or r.created_at)}
            for r in failed if (r.agent_id, r.task_id) not in ok_after]  # fmt: skip
    retrying = (await db.execute(select(Run).where(Run.status == RunStatus.failed, Run.retry_at.is_not(None)))).scalars().all()
    stuck = (await db.execute(select(Run).where(Run.status == RunStatus.queued, Run.created_at <= now - STUCK_QUEUED).limit(20))).scalars().all()
    blocked = (await db.execute(select(Task).where(Task.status == TaskStatus.blocked).order_by(Task.updated_at.desc()).limit(20))).scalars().all()
    approvals = (await db.execute(select(Approval).where(Approval.status == ApprovalStatus.failed, Approval.created_at >= now - timedelta(days=7))
                                  .order_by(Approval.id.desc()).limit(20))).scalars().all()  # fmt: skip
    docs = (await db.execute(select(KnowledgeDoc).where(KnowledgeDoc.status == DocStatus.failed).limit(20))).scalars().all()
    items = {
        "failed_runs": runs,
        "retrying": [{"id": r.id, "agent": names.get(r.agent_id), "attempt": r.attempt, "retry_at": _iso(r.retry_at), "error": (r.error or "")[:200]} for r in retrying],
        "stuck_runs": [{"id": r.id, "agent": names.get(r.agent_id), "trigger": r.trigger, "queued_at": _iso(r.created_at)} for r in stuck],
        "blocked_tasks": [{"id": t.id, "title": t.title, "agent": names.get(t.assignee_agent_id or 0), "reason": (t.result_summary or "")[:200]} for t in blocked],
        "failed_approvals": [{"id": a.id, "preview": a.preview[:160], "result": (a.result or "")[:200]} for a in approvals],
        "failed_docs": [{"id": d.id, "title": d.title, "error": (d.error or "")[:200]} for d in docs],
    }  # fmt: skip
    total = sum(len(v) for k, v in items.items() if k != "retrying")
    return {"total": total, **items}


@router.post("/runs/{run_id}/retry", status_code=202)
async def retry_run(run_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Retry a failed run now (same agent, task and instructions)."""
    run = await db.get(Run, run_id)
    if run is None or run.status != RunStatus.failed:
        raise HTTPException(404, "No failed run with that id.")
    run.retry_at = None
    job = (run.agent_id, run.trigger, run.task_id, run.conversation_id, run.note, run.attempt + 1)
    await db.commit()
    new_id = await enqueue_run(job[0], job[1], task_id=job[2], conversation_id=job[3], note=job[4], attempt=job[5])
    if new_id is None:
        raise HTTPException(409, "A run like this is already queued.")
    return {"run_id": new_id}
