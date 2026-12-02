"""An agent's work log: everything it was asked to do (tasks, scheduled duties, your chat requests), what it delivered,
and whether it is finished. Feeds the "Work & progress" tab on every agent (existing and future ones alike)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import Agent, Conversation, Deliverable, LLMUsage, Message, Mission, Routine, Run, RunStatus, Task, TaskStatus, User

# Task status → progress state shown to the Board.
TASK_STATE = {
    TaskStatus.backlog: "waiting", TaskStatus.todo: "waiting", TaskStatus.in_progress: "working",
    TaskStatus.review: "delivered", TaskStatus.done: "done", TaskStatus.blocked: "blocked",
}  # fmt: skip
RUN_STATE = {RunStatus.queued: "waiting", RunStatus.running: "working", RunStatus.succeeded: "done", RunStatus.failed: "failed"}
CHAT_STATE = {"streaming": "working", "complete": "done", "error": "failed"}
FINISHED = ("done", "delivered")
OPEN = ("waiting", "working")
PROBLEM = ("blocked", "failed")
STATES = ("waiting", "working", "delivered", "done", "blocked", "failed")


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


async def _asker(db: AsyncSession, created_by: str, users: dict[int, str], agents: dict[int, Agent]) -> str:
    kind, _, ref = (created_by or "").partition(":")
    if kind in ("user", "human") and ref.isdigit():
        return users.get(int(ref), "A team member")
    if kind == "agent" and ref.isdigit():
        a = agents.get(int(ref))
        return a.name if a else "Another agent"
    if kind == "routine" and ref.isdigit():
        r = await db.get(Routine, int(ref))
        return f"Routine: {r.name}" if r else "A routine"
    return {"system:watcher": "Watcher", "system:followups": "Follow-up schedule", "system:whatsapp": "WhatsApp reply",
            "template": "Company setup", "seed": "Company setup"}.get(created_by, "Inbound message" if kind == "inbound" else "System")  # fmt: skip


async def agent_work(db: AsyncSession, agent: Agent, viewer: User, *, limit: int = 100) -> dict[str, Any]:
    users = {u.id: u.name for u in (await db.execute(select(User))).scalars()}
    agents = {a.id: a for a in (await db.execute(select(Agent))).scalars()}
    items: list[dict[str, Any]] = []

    # 1) Tasks given to this agent.
    tasks = (await db.execute(select(Task).where(Task.assignee_agent_id == agent.id).order_by(Task.id.desc()).limit(limit))).scalars().all()
    ids = [t.id for t in tasks]
    deliverables: dict[int, list[dict[str, Any]]] = defaultdict(list)
    runs_by_task: dict[int, list[Run]] = defaultdict(list)
    cost: dict[int, float] = {}
    missions: dict[int, str] = {}
    if ids:
        for d in (await db.execute(select(Deliverable).where(Deliverable.task_id.in_(ids)).order_by(Deliverable.id))).scalars():
            deliverables[d.task_id].append({"id": d.id, "title": d.title, "kind": d.kind.value})
        for r in (await db.execute(select(Run).where(Run.task_id.in_(ids), Run.agent_id == agent.id).order_by(Run.id))).scalars():
            runs_by_task[r.task_id].append(r)
        cost = dict((await db.execute(select(LLMUsage.task_id, func.sum(LLMUsage.cost_usd))
                                      .where(LLMUsage.task_id.in_(ids), LLMUsage.agent_id == agent.id).group_by(LLMUsage.task_id))).all())  # fmt: skip
        mids = {t.mission_id for t in tasks if t.mission_id}
        if mids:
            missions = dict((await db.execute(select(Mission.id, Mission.title).where(Mission.id.in_(mids)))).all())
    for t in tasks:
        state = TASK_STATE[t.status]
        runs = runs_by_task.get(t.id, [])
        last = runs[-1] if runs else None
        problem = last.error if last is not None and last.status == RunStatus.failed and state not in FINISHED else None
        items.append({
            "id": f"task-{t.id}", "source": "task", "ref_id": t.id, "title": t.title, "asked_by": await _asker(db, t.created_by, users, agents),
            "asked_at": _iso(t.created_at), "request": _clip(t.description, 1500), "state": state, "status": t.status.value,
            "output": _clip(t.result_summary, 2000), "deliverables": deliverables.get(t.id, []),
            "finished_at": _iso(t.updated_at) if state in FINISHED else None, "attempts": len(runs), "problem": problem,
            "cost_usd": round(float(cost.get(t.id) or 0.0), 4), "mission": missions.get(t.mission_id) if t.mission_id else None,
            "priority": t.priority.value,
        })  # fmt: skip

    # 2) Scheduled duties (and heartbeat checklists) it ran.
    duty_runs = (await db.execute(select(Run).where(Run.agent_id == agent.id, Run.trigger == "duty", Run.status != RunStatus.skipped)
                                  .order_by(Run.id.desc()).limit(limit))).scalars().all()  # fmt: skip
    for r in duty_runs:
        state = RUN_STATE.get(r.status, "waiting")
        items.append({
            "id": f"run-{r.id}", "source": "duty", "ref_id": r.id, "title": _clip(r.note.splitlines()[0] if r.note else "Scheduled duty", 140),
            "asked_by": "Schedule", "asked_at": _iso(r.created_at), "request": _clip(r.note, 1500), "state": state, "status": r.status.value,
            "output": _clip(r.summary, 2000), "deliverables": [], "finished_at": _iso(r.finished_at) if state == "done" else None,
            "attempts": r.attempt, "problem": r.error if state == "failed" else None, "cost_usd": round(r.cost_usd, 4), "mission": None,
            "priority": None,
        })  # fmt: skip

    # 3) What you asked it in chat (your own chats only: chats are private per person).
    convs = dict((await db.execute(select(Conversation.id, Conversation.title)
                                   .where(Conversation.agent_id == agent.id, Conversation.user_id == viewer.id))).all())  # fmt: skip
    if convs:
        # Only the most recent messages (the page shows at most `limit` items): a long chat history isn't reloaded
        # in full every 15 s.
        recent = (await db.execute(select(Message).where(Message.conversation_id.in_(list(convs)))
                                   .order_by(Message.id.desc()).limit(limit * 3))).scalars().all()  # fmt: skip
        msgs = sorted(recent, key=lambda m: (m.conversation_id, m.id))
        pending: Message | None = None
        pairs: list[tuple[Message, Message | None]] = []
        for m in msgs:
            if m.role == "user":
                if pending is not None:
                    pairs.append((pending, None))
                pending = m
            elif pending is not None and m.conversation_id == pending.conversation_id:
                pairs.append((pending, m))
                pending = None
        if pending is not None:
            pairs.append((pending, None))
        for q, a in pairs[-limit:]:
            state = CHAT_STATE.get(a.status, "done") if a is not None else "waiting"
            items.append({
                "id": f"chat-{q.id}", "source": "chat", "ref_id": q.conversation_id, "title": _clip(q.content.splitlines()[0] if q.content else "(file)", 140),
                "asked_by": viewer.name, "asked_at": _iso(q.created_at), "request": _clip(q.content, 1500), "state": state,
                "status": a.status if a is not None else "waiting", "output": _clip(a.content, 2000) if a is not None else "",
                "deliverables": [], "finished_at": _iso(a.created_at) if a is not None and state == "done" else None, "attempts": 1,
                "problem": a.error if a is not None and state == "failed" else None, "cost_usd": round(a.cost_usd, 4) if a is not None else 0.0,
                "mission": None, "priority": None, "chat_title": convs.get(q.conversation_id),
            })  # fmt: skip

    items.sort(key=lambda i: i["asked_at"] or "", reverse=True)
    return {"summary": summarize(items), "items": items[:limit]}


def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_state = {s: 0 for s in STATES}
    for i in items:
        by_state[i["state"]] = by_state.get(i["state"], 0) + 1
    total = len(items)
    finished = sum(by_state[s] for s in FINISHED)
    week_ago = utcnow() - timedelta(days=7)
    done_week = sum(1 for i in items if i["finished_at"] and _aware(datetime.fromisoformat(i["finished_at"])) >= week_ago)
    durations = [
        (_aware(datetime.fromisoformat(i["finished_at"])) - _aware(datetime.fromisoformat(i["asked_at"]))).total_seconds()
        for i in items if i["source"] == "task" and i["finished_at"] and i["asked_at"]
    ]  # fmt: skip
    return {
        "total": total, "by_state": by_state, "finished": finished, "open": sum(by_state[s] for s in OPEN),
        "problems": sum(by_state[s] for s in PROBLEM), "completion_pct": round(finished * 100 / total) if total else 0,
        "finished_this_week": done_week, "avg_task_hours": round(sum(durations) / len(durations) / 3600, 1) if durations else None,
        "by_source": {s: sum(1 for i in items if i["source"] == s) for s in ("task", "duty", "chat")},
    }  # fmt: skip
