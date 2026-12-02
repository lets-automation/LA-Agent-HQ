"""Tasks (Kanban + detail), comments, goals, deliverables (view/download), runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.config import get_settings
from app.db import tenancy
from app.db.session import get_db
from app.models import (
    Agent,
    Conversation,
    Deliverable,
    DeliverableKind,
    Goal,
    GoalKind,
    GoalStatus,
    LLMUsage,
    Run,
    Task,
    TaskComment,
    TaskPriority,
    TaskStatus,
    User,
)
from app.runtime.queue import commit_and_wake
from app.services import export
from app.services import tasks as task_svc

router = APIRouter(prefix="/api", tags=["work"])


def _preview(d: Deliverable) -> str:
    """Short text preview (decks show their slide titles, not their JSON)."""
    if d.kind == DeliverableKind.slides:
        import json

        try:
            deck = json.loads(d.content)
            return "Slides: " + " · ".join(str(s.get("title") or "") for s in deck.get("slides") or [])[:300]
        except ValueError:
            return "Slides"
    return d.content[:300]


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


async def _names(db: AsyncSession) -> dict[int, Agent]:
    return {a.id: a for a in (await db.execute(select(Agent))).scalars()}


async def _users(db: AsyncSession) -> dict[int, str]:
    return {u.id: u.name for u in (await db.execute(select(User))).scalars()}


def _creator(created_by: str, agents: dict[int, Agent], users: dict[int, str]) -> str:
    kind, ident = task_svc.parse_actor(created_by)
    if kind == "agent" and ident in agents:
        return agents[ident].name
    if kind == "user" and ident in users:
        return users[ident]
    return "Board"


# --- tasks -------------------------------------------------------------------------------------------------------


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20_000)
    assignee_id: int | None = None
    goal_id: int | None = None
    priority: TaskPriority = TaskPriority.medium
    due_at: datetime | None = None


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=20_000)
    assignee_id: int | None = None
    goal_id: int | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    due_at: datetime | None = None


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


def task_row(t: Task, agents: dict[int, Agent], users: dict[int, str], goals: dict[int, Goal], extra: dict[str, Any]) -> dict[str, Any]:
    a = agents.get(t.assignee_agent_id) if t.assignee_agent_id else None
    g = goals.get(t.goal_id) if t.goal_id else None
    return {
        "id": t.id, "title": t.title, "description": t.description, "status": t.status.value, "priority": t.priority.value,
        "assignee_id": t.assignee_agent_id, "assignee_name": a.name if a else None, "assignee_avatar": a.avatar if a else None,
        "goal_id": t.goal_id, "goal_title": g.title if g else None, "created_by": _creator(t.created_by, agents, users),
        "due_at": _iso(t.due_at), "result_summary": t.result_summary, "conversation_id": t.conversation_id, "links": t.links or [],
        "created_at": _iso(t.created_at), "updated_at": _iso(t.updated_at), **extra,
    }  # fmt: skip


async def _get_task(db: AsyncSession, task_id: int) -> Task:
    t = await db.get(Task, task_id)
    if t is None:
        raise HTTPException(404, "Task not found.")
    return t


@router.get("/tasks")
async def list_tasks(status: TaskStatus | None = None, assignee_id: int | None = None, goal_id: int | None = None,
                     _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:  # fmt: skip
    q = select(Task).order_by(Task.updated_at.desc()).limit(500)
    if status is not None:
        q = q.where(Task.status == status)
    if assignee_id is not None:
        q = q.where(Task.assignee_agent_id == assignee_id)
    if goal_id is not None:
        q = q.where(Task.goal_id == goal_id)
    tasks = (await db.execute(q)).scalars().all()
    ids = [t.id for t in tasks]
    agents, users = await _names(db), await _users(db)
    goals = {g.id: g for g in (await db.execute(select(Goal))).scalars()}
    costs = await task_svc.task_costs(db, ids)
    n_comments = dict((await db.execute(select(TaskComment.task_id, func.count()).where(TaskComment.task_id.in_(ids)).group_by(TaskComment.task_id))).all()) if ids else {}
    n_delivs = dict((await db.execute(select(Deliverable.task_id, func.count()).where(Deliverable.task_id.in_(ids)).group_by(Deliverable.task_id))).all()) if ids else {}
    return [task_row(t, agents, users, goals, {"cost_usd": round(costs.get(t.id, 0.0), 4), "comments": n_comments.get(t.id, 0),
                                               "deliverables": n_delivs.get(t.id, 0)}) for t in tasks]  # fmt: skip


@router.post("/tasks", status_code=201)
async def create_task(body: TaskIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        task = await task_svc.create_task(db, title=body.title, description=body.description, created_by=f"user:{user.id}",
                                          goal_id=body.goal_id, assignee_id=body.assignee_id, priority=body.priority,
                                          due_at=body.due_at)  # fmt: skip
    except task_svc.TaskRuleError as exc:
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    return await get_task(task.id, user, db)


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    t = await _get_task(db, task_id)
    agents, users = await _names(db), await _users(db)
    goals = {g.id: g for g in (await db.execute(select(Goal))).scalars()}
    comments = (await db.execute(select(TaskComment).where(TaskComment.task_id == t.id).order_by(TaskComment.id))).scalars()
    delivs = (await db.execute(select(Deliverable).where(Deliverable.task_id == t.id).order_by(Deliverable.id))).scalars()
    runs = (await db.execute(select(Run).where(Run.task_id == t.id).order_by(Run.id.desc()).limit(20))).scalars()
    cost = (await task_svc.task_costs(db, [t.id])).get(t.id, 0.0)
    return task_row(t, agents, users, goals, {
        "cost_usd": round(cost, 4),
        "goal_chain": await task_svc.goal_chain(db, t.goal_id),
        "comment_list": [{
            "id": c.id, "body": c.body, "author_type": c.author_type, "created_at": _iso(c.created_at),
            "author": (agents[c.author_id].name if c.author_type == "agent" and c.author_id in agents
                       else "Update" if c.author_type == "system" else users.get(c.author_id, "Board")),
            "avatar": agents[c.author_id].avatar if c.author_type == "agent" and c.author_id in agents else None,
        } for c in comments],
        "deliverable_list": [deliverable_row(d, agents) for d in delivs],
        "run_list": [run_row(r, agents) for r in runs],
    })  # fmt: skip


@router.patch("/tasks/{task_id}")
async def update_task(task_id: int, body: TaskPatch, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    t = await _get_task(db, task_id)
    changes = body.model_dump(exclude_unset=True)
    try:
        if "goal_id" in changes and changes["goal_id"] is not None and await db.get(Goal, changes["goal_id"]) is None:
            raise task_svc.TaskRuleError("That goal doesn't exist.")
        for field in ("title", "description", "priority", "due_at", "goal_id"):
            if field in changes:
                setattr(t, field, changes[field])
        if "assignee_id" in changes and changes["assignee_id"] != t.assignee_agent_id:
            if changes["assignee_id"] is None:
                t.assignee_agent_id = None
            else:
                await task_svc.assign(db, t, changes["assignee_id"], by=user.name)
        if changes.get("status") is not None:
            await task_svc.set_status(db, t, changes["status"])
    except task_svc.TaskRuleError as exc:
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    return await get_task(t.id, user, db)


@router.post("/tasks/{task_id}/comments", status_code=201)
async def comment(task_id: int, body: CommentIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    t = await _get_task(db, task_id)
    await task_svc.add_comment(db, t, author_type="user", author_id=user.id, body=body.body)
    await commit_and_wake(db)
    return await get_task(t.id, user, db)


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    await db.delete(await _get_task(db, task_id))
    await db.commit()


# --- goals -------------------------------------------------------------------------------------------------------


class GoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    kind: GoalKind = GoalKind.goal
    parent_id: int | None = None
    owner_agent_id: int | None = None


class GoalPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    status: GoalStatus | None = None
    parent_id: int | None = None


@router.get("/goals")
async def list_goals(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    goals = (await db.execute(select(Goal).order_by(Goal.id))).scalars().all()
    counts = (await db.execute(select(Task.goal_id, Task.status, func.count()).where(Task.goal_id.is_not(None)).group_by(Task.goal_id, Task.status))).all()
    open_, done = {}, {}
    for gid, status, n in counts:
        bucket = done if status == TaskStatus.done else open_
        bucket[gid] = bucket.get(gid, 0) + n
    agents = await _names(db)
    return [{
        "id": g.id, "parent_id": g.parent_id, "kind": g.kind.value, "title": g.title, "description": g.description,
        "status": g.status.value, "owner": agents[g.owner_agent_id].name if g.owner_agent_id in agents else None,
        "open_tasks": open_.get(g.id, 0), "done_tasks": done.get(g.id, 0),
    } for g in goals]  # fmt: skip


@router.post("/goals", status_code=201)
async def create_goal(body: GoalIn, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    if body.parent_id is not None and await db.get(Goal, body.parent_id) is None:
        raise HTTPException(400, "Parent goal not found.")
    g = Goal(**body.model_dump())
    db.add(g)
    await db.commit()
    return {"id": g.id, "title": g.title}


@router.patch("/goals/{goal_id}")
async def update_goal(goal_id: int, body: GoalPatch, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    g = await db.get(Goal, goal_id)
    if g is None:
        raise HTTPException(404, "Goal not found.")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("parent_id") == goal_id:
        raise HTTPException(400, "A goal can't be its own parent.")
    for k, v in changes.items():
        setattr(g, k, v)
    await db.commit()
    return {"id": g.id, "title": g.title}


@router.delete("/goals/{goal_id}", status_code=204)
async def delete_goal(goal_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    g = await db.get(Goal, goal_id)
    if g is None:
        raise HTTPException(404, "Goal not found.")
    await db.delete(g)
    await db.commit()


# --- deliverables ------------------------------------------------------------------------------------------------


def deliverable_row(d: Deliverable, agents: dict[int, Agent], *, full: bool = False) -> dict[str, Any]:
    a = agents.get(d.agent_id) if d.agent_id else None
    out = {"id": d.id, "task_id": d.task_id, "kind": d.kind.value, "title": d.title, "agent_name": a.name if a else None,
           "agent_avatar": a.avatar if a else None, "created_at": _iso(d.created_at), "preview": _preview(d)}  # fmt: skip
    if full:
        out["content"] = d.content
    return out


@router.get("/deliverables")
async def list_deliverables(task_id: int | None = None, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    q = select(Deliverable).order_by(Deliverable.id.desc()).limit(200)
    if task_id is not None:
        q = q.where(Deliverable.task_id == task_id)
    agents = await _names(db)
    return [deliverable_row(d, agents) for d in (await db.execute(q)).scalars()]


@router.get("/deliverables/{deliverable_id}")
async def get_deliverable(deliverable_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    d = await db.get(Deliverable, deliverable_id)
    if d is None:
        raise HTTPException(404, "Deliverable not found.")
    return deliverable_row(d, await _names(db), full=True)


@router.get("/deliverables/{deliverable_id}/download")
async def download_deliverable(deliverable_id: int, format: str = Query(default="docx", pattern="^(md|docx|proposal|csv|xlsx|pptx)$"),
                               _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> Response:  # fmt: skip
    d = await db.get(Deliverable, deliverable_id)
    if d is None:
        raise HTTPException(404, "Deliverable not found.")
    safe = " ".join(d.title.split())[:80] or f"deliverable-{d.id}"
    if d.kind == DeliverableKind.slides or format == "pptx":
        if d.kind != DeliverableKind.slides:
            raise HTTPException(400, "Only decks can be downloaded as PowerPoint.")
        import json

        s = get_settings()
        company = await tenancy.current_row(db)
        try:
            deck = json.loads(d.content)
        except ValueError as exc:
            raise HTTPException(500, "This deck is damaged.") from exc
        data = export.slides_to_pptx(deck, company=company.name if company else s.company_name, tagline=s.company_tagline)
        mime, format = "application/vnd.openxmlformats-officedocument.presentationml.presentation", "pptx"
    elif format in ("docx", "proposal"):  # proposal = Word with the company letterhead
        agent = await db.get(Agent, d.agent_id) if d.agent_id else None
        branded = format == "proposal"
        subtitle = "Prepared by Lets Automation" if branded else f"Prepared by {agent.name if agent else 'LA Agent HQ'}"
        data = export.markdown_to_docx(d.content, d.title, subtitle=subtitle, branded=branded)
        mime, format = "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
    elif format == "xlsx":
        if d.kind != DeliverableKind.dataset:
            raise HTTPException(400, "Only datasets can be downloaded as Excel.")
        data = export.csv_to_xlsx_chart(d.content, d.title, (d.meta or {}).get("chart"))
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data, mime = d.content.encode(), "text/csv" if format == "csv" else "text/markdown"
    return Response(data, media_type=mime, headers={"Content-Disposition": export.content_disposition(f"{safe}.{format}", f"deliverable-{d.id}")})


# --- runs --------------------------------------------------------------------------------------------------------


async def hidden_chat_runs(db: AsyncSession, runs: list[Run], user: User) -> set[int]:
    """Chat runs belong to someone else's private chat (or a deleted one): show that they happened, not their content."""
    conv_ids = {r.conversation_id for r in runs if r.trigger == "chat" and r.conversation_id}
    owners = dict((await db.execute(select(Conversation.id, Conversation.user_id).where(Conversation.id.in_(conv_ids)))).all()) if conv_ids else {}
    return {r.id for r in runs if r.trigger == "chat" and (r.conversation_id is None or owners.get(r.conversation_id) != user.id)}


def run_row(r: Run, agents: dict[int, Agent], *, full: bool = False, private: bool = False) -> dict[str, Any]:
    a = agents.get(r.agent_id)
    out = {
        "id": r.id, "agent_id": r.agent_id, "agent_name": a.name if a else None, "agent_avatar": a.avatar if a else None,
        "trigger": r.trigger, "status": r.status.value, "task_id": r.task_id, "conversation_id": r.conversation_id,
        "created_at": _iso(r.created_at), "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at),
        "cost_usd": round(r.cost_usd, 4), "summary": r.summary[:400], "error": r.error, "steps": len(r.steps_json or []),
    }  # fmt: skip
    if full:
        out |= {"summary": r.summary, "step_list": r.steps_json or [], "note": r.note}
    if private:
        out |= {"summary": "Private chat with another person.", "steps": 0, "conversation_id": None, "private": True}
    return out


@router.get("/runs")
async def list_runs(agent_id: int | None = None, limit: int = Query(default=50, le=200), user: User = Depends(current_user),
                    db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:  # fmt: skip
    q = select(Run).order_by(Run.id.desc()).limit(limit)
    if agent_id is not None:
        q = q.where(Run.agent_id == agent_id)
    agents = await _names(db)
    runs = list((await db.execute(q)).scalars())
    hidden = await hidden_chat_runs(db, runs, user)
    return [run_row(r, agents, private=r.id in hidden) for r in runs]


@router.get("/runs/{run_id}")
async def get_run(run_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    r = await db.get(Run, run_id)
    if r is None or r.id in await hidden_chat_runs(db, [r], user):
        raise HTTPException(404, "Run not found.")
    return run_row(r, await _names(db), full=True)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


@router.get("/runs/{run_id}/timeline")
async def run_timeline(run_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Model calls (from the usage ledger) and tool steps of one run on one time axis, in ms from the run's start."""
    r = await db.get(Run, run_id)
    if r is None or r.id in await hidden_chat_runs(db, [r], user):
        raise HTTPException(404, "Run not found.")
    calls = (await db.execute(select(LLMUsage).where(LLMUsage.run_id == run_id).order_by(LLMUsage.id))).scalars().all()
    origin = _aware(r.started_at or r.created_at)
    items: list[dict[str, Any]] = []
    for c in calls:  # the ledger row is written when the call ends
        end = _aware(c.created_at)
        start_ms = int((end - origin).total_seconds() * 1000) - c.duration_ms
        items.append({"kind": "model", "label": c.model, "purpose": c.purpose, "start_ms": max(0, start_ms), "ms": c.duration_ms,
                      "input_tokens": c.input_tokens + c.cache_read_tokens + c.cache_write_tokens, "output_tokens": c.output_tokens,
                      "cost_usd": round(c.cost_usd, 5), "status": "done"})  # fmt: skip
    for s in r.steps_json or []:
        if not s.get("at"):
            continue  # steps from before Group E carry no timing
        try:
            start_ms = int((_aware(datetime.fromisoformat(s["at"])) - origin).total_seconds() * 1000)
        except (TypeError, ValueError):
            continue
        items.append({"kind": "tool", "label": s.get("tool", ""), "summary": s.get("summary", ""), "start_ms": max(0, start_ms),
                      "ms": int(s.get("ms") or 0), "status": s.get("status", "done")})  # fmt: skip
    items.sort(key=lambda i: i["start_ms"])
    end_at = _aware(r.finished_at) if r.finished_at else None
    total = int((end_at - origin).total_seconds() * 1000) if end_at else max((i["start_ms"] + i["ms"] for i in items), default=0)
    model_ms = sum(i["ms"] for i in items if i["kind"] == "model")
    tool_ms = sum(i["ms"] for i in items if i["kind"] == "tool")
    return {"run_id": r.id, "status": r.status.value, "total_ms": max(total, 0), "model_ms": model_ms, "tool_ms": tool_ms,
            "calls": len(calls), "tokens": sum(c.input_tokens + c.output_tokens + c.cache_read_tokens + c.cache_write_tokens for c in calls),
            "items": items}  # fmt: skip
