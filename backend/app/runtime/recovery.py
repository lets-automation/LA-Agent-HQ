"""Failure handling shared by the runner, the queue's crash handler and restart recovery.

One owner for "a run failed": mark it failed, schedule the self-healing retry (non-chat runs), and put back the
inbox items it had taken so the retry sees them. `recover_interrupted` finds work a restart, crash or job timeout
left behind (chat replies stuck in `streaming`, runs stuck in `running`) and closes it the same way, so a chat never
stays "busy" forever and agents don't show "working" forever.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import tenancy
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Approval, ApprovalStatus, InboxItem, Message, Run, RunStatus, Task, TaskStatus

log = logging.getLogger(__name__)

INTERRUPTED_CHAT = "Interrupted: the server restarted while answering. Press regenerate to try again."
INTERRUPTED_RUN = "Interrupted: the run stopped unexpectedly (server restart, crash or time limit)."
INTERRUPTED_APPROVAL = ("Interrupted while it was being performed (server restart). It may or may not have gone out: "
                        "check before approving it again.")


def plan_retry(run: Run, retryable: bool) -> str:
    """Set `run.retry_at` when a failed non-chat run should be retried. Returns the note for the task/Board ('' = none)."""
    s = get_settings()
    if run.trigger == "chat" or not retryable or run.attempt >= s.run_max_attempts:
        return ""
    waits = [int(x) for x in s.run_retry_minutes.split(",") if x.strip().isdigit()] or [5]
    wait = waits[min(run.attempt - 1, len(waits) - 1)]
    run.retry_at = utcnow() + timedelta(minutes=wait)
    return f"I'll retry automatically in {wait} min (attempt {run.attempt + 1} of {s.run_max_attempts})."


async def restore_inbox(db: AsyncSession, run: Run) -> None:
    """Mark the inbox items this run had taken as unread again (the retry or next heartbeat handles them)."""
    ids = [int(i) for i in (run.inbox_ids or [])]
    if ids:
        for item in (await db.execute(select(InboxItem).where(InboxItem.id.in_(ids)))).scalars():
            item.read = False


async def fail_run(db: AsyncSession, run: Run, error: str, *, retryable: bool = True) -> str:
    """Close a run as failed the standard way. Caller commits. Returns the retry note ('' = no retry)."""
    run.status, run.error, run.finished_at = RunStatus.failed, error, utcnow()
    if run.trigger == "chat":
        return ""
    note = plan_retry(run, retryable)
    await restore_inbox(db, run)
    return note


async def recover_interrupted(*, chat: bool, background: bool, older_than_minutes: float = 0) -> dict[str, int]:
    """Close work left behind by a restart/crash/timeout. `chat`: chat replies + chat runs (they live in the API
    process); `background`: task/inbox/duty runs (the worker in worker mode). Only touches items started more than
    `older_than_minutes` ago (0 = everything, used at process start). Works across all companies."""
    from app.runtime.queue import commit_and_wake  # local: queue imports this module
    from app.services import tasks as task_svc

    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    out = {"messages": 0, "runs": 0, "approvals": 0}
    async with sessionmaker()() as db:
        if chat:
            stuck = (await db.execute(select(Message).where(Message.status == "streaming", Message.created_at <= cutoff))).scalars().all()
            for m in stuck:
                m.status, m.error = "error", INTERRUPTED_CHAT
            out["messages"] = len(stuck)
            # Approvals are performed in the API process, like chat turns.
            claimed = (await db.execute(select(Approval).execution_options(all_companies=True).where(
                Approval.status == ApprovalStatus.executing, Approval.decided_at <= cutoff))).scalars().all()  # fmt: skip
            for a in claimed:
                a.status, a.result = ApprovalStatus.failed, INTERRUPTED_APPROVAL
            out["approvals"] = len(claimed)
        triggers: list[Any] = []
        if chat:
            triggers.append(Run.trigger == "chat")
        if background:
            triggers.append(Run.trigger != "chat")
        if triggers:
            runs = (await db.execute(select(Run).execution_options(all_companies=True).where(
                Run.status == RunStatus.running, or_(*triggers),
                or_(Run.started_at <= cutoff, Run.started_at.is_(None))))).scalars().all()  # fmt: skip
            for run in runs:
                with tenancy.use_company(run.company_id):
                    note = await fail_run(db, run, INTERRUPTED_RUN)
                    task = await db.get(Task, run.task_id) if run.task_id else None
                    if task is not None and task.status == TaskStatus.in_progress:
                        await task_svc.add_comment(db, task, author_type="system", author_id=0,
                                                   body=f"{INTERRUPTED_RUN} {note}".strip())  # fmt: skip
            out["runs"] = len(runs)
        if any(out.values()):
            await commit_and_wake(db)
            log.warning("recovered interrupted work: %s", out)
    return out
