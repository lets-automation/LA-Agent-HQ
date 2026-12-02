"""Budget: this month's spend vs limit, by agent / model / task / day; usage analytics (person, mission, engine…)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.config import get_settings
from app.db import tenancy
from app.db.session import get_db
from app.llm.gateway import month_start
from app.models import Agent, Conversation, LLMUsage, Mission, Task, User

router = APIRouter(prefix="/api/budget", tags=["budget"])


def _month_bounds(month: str | None) -> tuple[datetime, datetime]:
    tz = ZoneInfo(get_settings().timezone)
    if month:
        try:
            start = datetime.strptime(month, "%Y-%m").replace(tzinfo=tz)
        except ValueError as exc:
            raise HTTPException(400, "Month must look like 2026-10.") from exc
    else:
        start = month_start()
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end


@router.get("")
async def summary(month: str | None = Query(default=None), _user: User = Depends(current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:  # fmt: skip
    start, end = _month_bounds(month)
    tz = start.tzinfo
    company = await tenancy.current_row(db)
    agents = {a.id: a for a in (await db.execute(select(Agent))).scalars()}
    utc_start, utc_end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    rows = (await db.execute(select(LLMUsage).where(LLMUsage.created_at >= utc_start, LLMUsage.created_at < utc_end))).scalars().all()

    by_agent: dict[int | None, dict[str, float]] = defaultdict(lambda: {"cost": 0.0, "calls": 0})
    by_model: dict[str, dict[str, float]] = defaultdict(lambda: {"cost": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0})
    by_task: dict[int, float] = defaultdict(float)
    by_day: dict[str, float] = defaultdict(float)
    total = 0.0
    for r in rows:
        total += r.cost_usd
        by_agent[r.agent_id]["cost"] += r.cost_usd
        by_agent[r.agent_id]["calls"] += 1
        m = by_model[r.model]
        m["cost"] += r.cost_usd
        m["calls"] += 1
        m["input_tokens"] += r.input_tokens + r.cache_read_tokens + r.cache_write_tokens
        m["output_tokens"] += r.output_tokens
        if r.task_id:
            by_task[r.task_id] += r.cost_usd
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
        by_day[created.astimezone(tz).strftime("%Y-%m-%d")] += r.cost_usd

    days = []
    d = start
    while d < end:
        key = d.strftime("%Y-%m-%d")
        days.append({"date": key, "cost": round(by_day.get(key, 0.0), 4)})
        d += timedelta(days=1)

    agent_rows = []
    for agent_id, v in sorted(by_agent.items(), key=lambda kv: -kv[1]["cost"]):
        a = agents.get(agent_id) if agent_id else None
        agent_rows.append({
            "agent_id": agent_id, "name": a.name if a else "System", "avatar": a.avatar if a else "⚙️",
            "cost": round(v["cost"], 4), "calls": int(v["calls"]), "limit": a.monthly_budget_usd if a else None,
        })  # fmt: skip
    for a in agents.values():  # agents with no spend still show with their limit
        if a.id not in by_agent:
            agent_rows.append({"agent_id": a.id, "name": a.name, "avatar": a.avatar, "cost": 0.0, "calls": 0, "limit": a.monthly_budget_usd})

    return {
        "month": start.strftime("%Y-%m"),
        "limit": company.monthly_budget_usd if company else get_settings().monthly_budget_usd,
        "spent": round(total, 4),
        "calls": len(rows),
        "by_agent": agent_rows,
        "by_model": [{"model": k, **{kk: round(vv, 4) for kk, vv in v.items()}} for k, v in sorted(by_model.items(), key=lambda kv: -kv[1]["cost"])],
        "by_task": [{"task_id": k, "cost": round(v, 4)} for k, v in sorted(by_task.items(), key=lambda kv: -kv[1])[:20]],
        "by_day": days,
    }


def engine_of(model: str) -> str:
    """'claude-cli:sonnet' -> 'Claude plan', 'codex-cli:gpt-5' -> 'ChatGPT plan', anything else -> 'API key'."""
    prefix = model.split(":", 1)[0] if ":" in model else ""
    return {"claude-cli": "Claude plan", "codex-cli": "ChatGPT plan"}.get(prefix, "API key")


@router.get("/analytics")
async def analytics(month: str | None = Query(default=None), _user: User = Depends(current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:  # fmt: skip
    """Who and what used the AI this month: by person (their chats), mission, agent, purpose and engine, plus a daily
    series of calls / tokens / cost and the average model-call time. Subscription calls cost $0 but still count."""
    start, end = _month_bounds(month)
    tz = start.tzinfo
    utc_start, utc_end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    rows = (await db.execute(select(LLMUsage).where(LLMUsage.created_at >= utc_start, LLMUsage.created_at < utc_end))).scalars().all()
    agents = {a.id: a for a in (await db.execute(select(Agent))).scalars()}
    users = {u.id: u.name for u in (await db.execute(select(User))).scalars()}
    conv_ids = {r.conversation_id for r in rows if r.conversation_id}
    conv_user = dict((await db.execute(select(Conversation.id, Conversation.user_id).where(Conversation.id.in_(conv_ids)))).all()) if conv_ids else {}
    task_ids = {r.task_id for r in rows if r.task_id}
    task_mission = dict((await db.execute(select(Task.id, Task.mission_id).where(Task.id.in_(task_ids)))).all()) if task_ids else {}
    mission_ids = {m for m in task_mission.values() if m}
    missions = dict((await db.execute(select(Mission.id, Mission.title).where(Mission.id.in_(mission_ids)))).all()) if mission_ids else {}

    def bucket() -> dict[str, float]:
        return {"calls": 0, "tokens": 0, "cost": 0.0, "ms": 0}

    groups: dict[str, dict[Any, dict[str, float]]] = {k: defaultdict(bucket) for k in ("person", "mission", "agent", "purpose", "engine")}
    by_day: dict[str, dict[str, float]] = defaultdict(bucket)
    total = bucket()
    for r in rows:
        tokens = r.input_tokens + r.output_tokens + r.cache_read_tokens + r.cache_write_tokens
        uid = conv_user.get(r.conversation_id) if r.conversation_id else None
        mid = task_mission.get(r.task_id) if r.task_id else None
        keys = {"person": uid, "mission": mid, "agent": r.agent_id, "purpose": r.purpose, "engine": engine_of(r.model)}
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
        for b in [*(groups[g][k] for g, k in keys.items()), by_day[created.astimezone(tz).strftime("%Y-%m-%d")], total]:
            b["calls"] += 1
            b["tokens"] += tokens
            b["cost"] += r.cost_usd
            b["ms"] += r.duration_ms

    def label(group: str, key: Any) -> str:
        if group == "person":
            return users.get(key, "Deleted user") if key else "Agents on their own"
        if group == "mission":
            return missions.get(key, f"Mission {key}") if key else "Not part of a mission"
        if group == "agent":
            return agents[key].name if key in agents else "System"
        return str(key)

    def out(b: dict[str, float]) -> dict[str, Any]:
        return {"calls": int(b["calls"]), "tokens": int(b["tokens"]), "cost": round(b["cost"], 4),
                "avg_ms": int(b["ms"] / b["calls"]) if b["calls"] else 0}  # fmt: skip

    days, d = [], start
    while d < end:
        key = d.strftime("%Y-%m-%d")
        days.append({"date": key, **out(by_day.get(key, bucket()))})
        d += timedelta(days=1)
    return {
        "month": start.strftime("%Y-%m"),
        "total": out(total),
        **{group: [{"key": k, "label": label(group, k), **out(v)}
                   for k, v in sorted(items.items(), key=lambda kv: (-kv[1]["cost"], -kv[1]["tokens"]))]
           for group, items in groups.items()},
        "by_day": days,
    }
