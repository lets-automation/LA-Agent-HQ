"""Today (the home page): what needs you, who is working, what runs later today, what was delivered, and the team."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter
from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import attention as attention_api
from app.api.approvals import approval_out
from app.api.deps import current_user
from app.api.hires import hire_out
from app.api.tasks import deliverable_row, hidden_chat_runs
from app.config import get_settings
from app.db import tenancy
from app.db.base import utcnow
from app.db.session import get_db
from app.llm import gateway
from app.models import (
    Agent,
    AgentStatus,
    Approval,
    ApprovalStatus,
    Conversation,
    Deliverable,
    HireRequest,
    HireStatus,
    Message,
    Routine,
    Run,
    RunStatus,
    Task,
    TaskStatus,
    User,
)
from app.services import engines
from app.tools.tasks import QUESTION_PREFIX

router = APIRouter(prefix="/api", tags=["today"])

LIST_LIMIT = 6  # cards per section; the section links to the full page for the rest
QUESTION_DAYS = 7  # an unanswered question older than this is no longer shown as waiting
TRIGGER_LABEL = {
    "heartbeat": "Checking its inbox and tasks",
    "inbox": "Reading a new message",
    "chat": "Answering a chat",
    "mission": "Working on a mission step",
    "webhook": "Handling an incoming webhook",
    "manual": "Running on request",
}


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _duty_name(note: str | None) -> str:
    """'Weekly scan: look at …' -> 'Weekly scan'; 'Heartbeat checklist (go through …):' -> 'Heartbeat checklist'."""
    first = (note or "").strip().split("\n", 1)[0]
    name = first.split(":", 1)[0].split(" (", 1)[0].strip()
    return (name[:79] + "…" if len(name) > 80 else name) or "Scheduled duty"


def _next_today(expr: str | None, now: datetime, end: datetime) -> datetime | None:
    """Next firing of a 5-field cron (local time) before `end`, or None (also for an invalid expression)."""
    if not expr:
        return None
    try:
        nxt = croniter(expr, now).get_next(datetime)
    except (ValueError, KeyError):
        return None
    return nxt if nxt < end else None


async def _later_today(db: AsyncSession, agents: dict[int, Agent], now: datetime, end: datetime) -> list[dict[str, Any]]:
    """Scheduled work still to come today: duties, standing heartbeat checklists and routines (what the scheduler fires)."""
    items: list[dict[str, Any]] = []

    def add(at: datetime | None, agent: Agent | None, label: str, kind: str) -> None:
        if at is not None:
            items.append({"at": at.isoformat(), "label": label, "kind": kind, "agent_id": agent.id if agent else None,
                          "agent_name": agent.name if agent else None, "agent_avatar": agent.avatar if agent else None})  # fmt: skip

    for a in agents.values():
        if a.status != AgentStatus.active:
            continue
        for duty in a.duties or []:
            add(_next_today(duty.get("cron"), now, end), a, str(duty.get("name") or "Scheduled duty"), "duty")
        if (a.heartbeat_checklist or "").strip():  # a plain heartbeat only wakes the agent when it has work: not listed
            add(_next_today(a.heartbeat_cron, now, end), a, "Heartbeat checklist", "checklist")
    for r in (await db.execute(select(Routine).where(Routine.enabled.is_(True), Routine.cron.is_not(None)))).scalars():
        agent = agents.get(r.agent_id) if r.agent_id else None
        if agent is None or agent.status == AgentStatus.active:
            add(_next_today(r.cron, now, end), agent, f"Routine: {r.name}", "routine")
    items.sort(key=lambda i: i["at"])
    return items


async def _open_questions(db: AsyncSession, user: User, agents: dict[int, Agent], now: datetime) -> list[dict[str, Any]]:
    """Questions agents asked in the viewer's own chats (ask_board) that nobody has answered since."""
    rows = (await db.execute(
        select(Message, Conversation.id).join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.user_id == user.id, Conversation.archived.is_(False), Message.role == "assistant",
               Message.content.startswith(QUESTION_PREFIX), Message.created_at >= now - timedelta(days=QUESTION_DAYS))
        .order_by(Message.id.desc()).limit(50)
    )).all()  # fmt: skip
    if not rows:
        return []
    conv_ids = {cid for _, cid in rows}
    answered_up_to = dict((await db.execute(
        select(Message.conversation_id, func.max(Message.id))
        .where(Message.conversation_id.in_(conv_ids), Message.role == "user").group_by(Message.conversation_id)
    )).all())  # fmt: skip
    by_name = {a.name: a for a in agents.values()}
    out = []
    for m, cid in rows:
        if answered_up_to.get(cid, 0) > m.id:
            continue
        card = next((c for c in m.cards or [] if c.get("kind") == "question"), {})
        agent = by_name.get(str(card.get("agent") or ""))
        out.append({"message_id": m.id, "conversation_id": cid, "question": str(card.get("question") or m.content[len(QUESTION_PREFIX):]).strip(),
                    "agent_id": agent.id if agent else None, "agent_name": agent.name if agent else card.get("agent"),
                    "agent_avatar": agent.avatar if agent else None, "created_at": _iso(m.created_at)})  # fmt: skip
    return out


def _run_label(r: Run, task_titles: dict[int, str], private: bool) -> str:
    if r.task_id and r.task_id in task_titles:
        return task_titles[r.task_id]
    if r.trigger == "duty":
        return _duty_name(r.note)
    if r.trigger == "chat" and private:
        return "Answering someone's private chat"
    return TRIGGER_LABEL.get(r.trigger, f"{r.trigger.replace('_', ' ').capitalize()} run")


@router.get("/today")
async def today(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    now = utcnow()
    tz = ZoneInfo(get_settings().timezone)
    local = now.astimezone(tz)
    end_of_day = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    since_yesterday = (end_of_day - timedelta(days=2)).astimezone(timezone.utc)
    company = await tenancy.current_row(db)
    agents = {a.id: a for a in (await db.execute(select(Agent).order_by(Agent.id))).scalars()}

    # --- needs you
    pending = Approval.status == ApprovalStatus.pending
    approvals = list((await db.execute(select(Approval).where(pending).order_by(Approval.id.desc()).limit(LIST_LIMIT))).scalars())
    approvals_total = (await db.execute(select(func.count()).select_from(Approval).where(pending))).scalar_one()
    hire_pending = HireRequest.status == HireStatus.pending
    hires = list((await db.execute(select(HireRequest).where(hire_pending).order_by(HireRequest.id.desc()).limit(LIST_LIMIT))).scalars())
    hires_total = (await db.execute(select(func.count()).select_from(HireRequest).where(hire_pending))).scalar_one()
    # Delivered work a person asked for waits for their review; work an agent asked for is reviewed by that agent.
    for_review = (Task.status == TaskStatus.review) & or_(Task.created_by.startswith("user:"), Task.created_by.startswith("human"))
    review = list((await db.execute(select(Task).where(for_review).order_by(Task.updated_at.desc()).limit(LIST_LIMIT))).scalars())
    review_total = (await db.execute(select(func.count()).select_from(Task).where(for_review))).scalar_one()
    problems = await attention_api.collect(db)
    questions = await _open_questions(db, user, agents, now)

    # --- working now: running runs, and queued ones not yet stuck (stuck ones are listed under problems)
    live = list((await db.execute(
        select(Run).where(or_(Run.status == RunStatus.running,
                              (Run.status == RunStatus.queued) & (Run.created_at > now - attention_api.STUCK_QUEUED)))
        .order_by(Run.id.desc()).limit(20)
    )).scalars())  # fmt: skip
    hidden = await hidden_chat_runs(db, live, user)
    task_ids = {r.task_id for r in live if r.task_id}
    task_titles = dict((await db.execute(select(Task.id, Task.title).where(Task.id.in_(task_ids)))).all()) if task_ids else {}
    working = []
    for r in live:
        a = agents.get(r.agent_id)
        working.append({
            "run_id": r.id, "status": r.status.value, "agent_id": r.agent_id, "agent_name": a.name if a else None,
            "agent_avatar": a.avatar if a else None, "label": _run_label(r, task_titles, r.id in hidden), "trigger": r.trigger,
            "task_id": r.task_id, "conversation_id": None if r.id in hidden else r.conversation_id,
            "steps": 0 if r.id in hidden else len(r.steps_json or []), "started_at": _iso(r.started_at), "queued_at": _iso(r.created_at),
        })  # fmt: skip

    # --- later today (nothing while the company is paused: the scheduler skips paused companies)
    later = [] if company is not None and company.paused else await _later_today(db, agents, local, end_of_day)

    # --- delivered since the start of yesterday (company time)
    recent = Deliverable.created_at >= since_yesterday
    delivered_rows = list((await db.execute(select(Deliverable).where(recent).order_by(Deliverable.id.desc()).limit(LIST_LIMIT))).scalars())
    delivered_total = (await db.execute(select(func.count()).select_from(Deliverable).where(recent))).scalar_one()
    d_task_ids = {d.task_id for d in delivered_rows if d.task_id}
    task_status = dict((await db.execute(select(Task.id, Task.status).where(Task.id.in_(d_task_ids)))).all()) if d_task_ids else {}
    delivered = [{**deliverable_row(d, agents), "task_status": task_status[d.task_id].value if d.task_id in task_status else None}
                 for d in delivered_rows]  # fmt: skip

    # --- team: one plain-language state per agent
    busy = {w["agent_id"]: w for w in working if w["status"] == "running"}
    waiting_on_you: dict[int, int] = {}
    for (agent_id,) in (await db.execute(select(Approval.agent_id).where(pending))).all():
        if agent_id:
            waiting_on_you[agent_id] = waiting_on_you.get(agent_id, 0) + 1
    for q in questions:
        if q["agent_id"]:
            waiting_on_you[q["agent_id"]] = waiting_on_you.get(q["agent_id"], 0) + 1
    failed = {r["agent_id"] for r in problems["failed_runs"]}
    next_at: dict[int, str] = {}
    for item in later:
        if item["agent_id"] and item["agent_id"] not in next_at:
            next_at[item["agent_id"]] = item["at"]
    team = []
    for a in agents.values():
        if a.status == AgentStatus.terminated:
            continue
        state = ("paused" if a.status == AgentStatus.paused else "working" if a.id in busy
                 else "needs_you" if waiting_on_you.get(a.id) else "failed" if a.id in failed else "idle")  # fmt: skip
        team.append({"id": a.id, "name": a.name, "title": a.title, "avatar": a.avatar, "is_chief": a.is_chief, "state": state,
                     "doing": busy[a.id]["label"] if a.id in busy else None, "waiting_on_you": waiting_on_you.get(a.id, 0),
                     "next_at": next_at.get(a.id)})  # fmt: skip

    needs_you = {
        "approvals": [await approval_out(db, a) for a in approvals], "approvals_total": approvals_total,
        "hires": [await hire_out(db, h) for h in hires], "hires_total": hires_total,
        "review": [{"id": t.id, "title": t.title, "agent_id": t.assignee_agent_id,
                    "agent_name": agents[t.assignee_agent_id].name if t.assignee_agent_id in agents else None,
                    "agent_avatar": agents[t.assignee_agent_id].avatar if t.assignee_agent_id in agents else None,
                    "updated_at": _iso(t.updated_at)} for t in review],
        "review_total": review_total, "questions": questions, "problems": problems,
    }  # fmt: skip
    needs_total = approvals_total + hires_total + review_total + problems["total"] + len(questions)
    return {
        "now": now.isoformat(),
        "timezone": get_settings().timezone,
        "paused": bool(company and company.paused),
        "counts": {"needs_you": needs_total, "working": len(working), "delivered": delivered_total},
        "needs_you": needs_you,
        "working": working,
        "later": later[:LIST_LIMIT],
        "delivered": delivered,
        "team": team,
        "spend": {
            "spent": round(await gateway.spent_this_month(), 4),
            "limit": company.monthly_budget_usd if company else get_settings().monthly_budget_usd,
            "engine": engines.ENGINE_NAMES.get(engines.active_engine(company), "API key"),
        },
    }
