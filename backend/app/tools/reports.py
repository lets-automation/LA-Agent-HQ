"""company_report: facts about today's (or this week's) operations, for the daily Board brief and the Ops Reporter."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, select

from app.config import get_settings
from app.db import tenancy
from app.db.session import sessionmaker
from app.llm.gateway import spent_this_month
from app.models import (
    Agent,
    Approval,
    ApprovalStatus,
    Deliverable,
    HireRequest,
    HireStatus,
    Lead,
    LLMUsage,
    Run,
    RunStatus,
    Task,
    TaskStatus,
)
from app.tools.base import Tool, ToolContext, register


class ReportInput(BaseModel):
    period: Literal["today", "week"] = "today"


async def build_report(period: str = "today") -> str:
    tz = ZoneInfo(get_settings().timezone)
    now = datetime.now(tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=0 if period == "today" else 6)
    since = start.astimezone(timezone.utc)
    async with sessionmaker()() as db:
        names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
        runs = (await db.execute(select(Run).where(Run.created_at >= since))).scalars().all()
        spend = (await db.execute(select(LLMUsage.agent_id, func.sum(LLMUsage.cost_usd)).where(LLMUsage.created_at >= since)
                                  .group_by(LLMUsage.agent_id))).all()  # fmt: skip
        done = (await db.execute(select(Task).where(Task.status == TaskStatus.done, Task.updated_at >= since))).scalars().all()
        blocked = (await db.execute(select(Task).where(Task.status == TaskStatus.blocked))).scalars().all()
        review = (await db.execute(select(Task).where(Task.status == TaskStatus.review))).scalars().all()
        delivs = (await db.execute(select(Deliverable).where(Deliverable.created_at >= since))).scalars().all()
        leads = (await db.execute(select(Lead).where(Lead.created_at >= since))).scalars().all()
        pending = (await db.execute(select(Approval).where(Approval.status == ApprovalStatus.pending))).scalars().all()
        hires = (await db.execute(select(func.count()).select_from(HireRequest).where(HireRequest.status == HireStatus.pending))).scalar_one()
        company = await tenancy.current_row(db)
    month = await spent_this_month()

    per_agent: dict[int, Counter[str]] = defaultdict(Counter)
    for r in runs:
        per_agent[r.agent_id][r.status.value] += 1
    cost = {aid: float(c or 0) for aid, c in spend}
    lines = [f"Operations report — {'today' if period == 'today' else 'last 7 days'} (since {start:%d %b %H:%M} IST)", "",
             "Agent activity (runs: succeeded/failed/skipped · AI cost):"]  # fmt: skip
    for aid in sorted(set(per_agent) | set(cost), key=lambda a: names.get(a, "")):
        if aid is None:
            continue
        c = per_agent.get(aid, Counter())
        lines.append(f"- {names.get(aid, aid)}: {c[RunStatus.succeeded.value]}/{c[RunStatus.failed.value]}/{c[RunStatus.skipped.value]}"
                     f" · ${cost.get(aid, 0):.2f}")  # fmt: skip
    if len(lines) == 3:
        lines.append("- No agent activity.")
    lines += ["", f"Tasks finished ({len(done)}):", *[f"- #{t.id} {t.title} ({names.get(t.assignee_agent_id, 'unassigned')})" for t in done[:20]]]
    lines += ["", f"Waiting for review ({len(review)}):", *[f"- #{t.id} {t.title}" for t in review[:10]]]
    lines += ["", f"Blocked ({len(blocked)}):", *[f"- #{t.id} {t.title}: {t.result_summary[:120]}" for t in blocked[:10]]]
    lines += ["", f"Deliverables ({len(delivs)}):", *[f"- #{d.id} {d.title}" for d in delivs[:20]]]
    by_finder = Counter(names.get(int(lead.created_by.split(':')[1]), "agent") if lead.created_by.startswith("agent:") else "staff" for lead in leads)
    lines += ["", f"New leads: {len(leads)}" + (f" ({', '.join(f'{k}: {v}' for k, v in by_finder.items())})" if leads else "")]
    lines += ["", f"Waiting in Approvals: {len(pending)} action(s), {hires} hire(s)",
              *[f"- #{a.id} {a.preview.splitlines()[0][:100]}" for a in pending[:10]]]  # fmt: skip
    budget = company.monthly_budget_usd if company else get_settings().monthly_budget_usd
    lines += ["", f"AI spend {'today' if period == 'today' else 'this week'}: ${sum(cost.values()):.2f} · month to date: "
              f"${month:.2f} of ${budget:.2f}"]  # fmt: skip
    return "\n".join(lines)


async def _report(_ctx: ToolContext, args: ReportInput) -> str:
    return await build_report(args.period)


register(Tool(name="company_report", description=(
    "Facts about today's (or the last 7 days') operations: each agent's runs and cost, tasks finished/blocked/in "
    "review, deliverables, new leads, what waits in Approvals, and spend vs budget. Use it for briefs and reviews."),
    input_model=ReportInput, side_effect="read", handler=_report, status=lambda a: f"Compiled the {a.period} report"))  # fmt: skip
