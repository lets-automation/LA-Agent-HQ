"""Board alerts: budget thresholds, plan limits, engine fallback. Each alert has a dedupe key so it fires once.

Alerts show in the sidebar bell (all users) and go out as an `alert` event (Phase B forwards them to Telegram).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import tenancy
from app.db.session import sessionmaker
from app.models import Agent, Alert
from app.runtime import events

log = logging.getLogger(__name__)

DEFAULT_BUDGET_WARN = 80


def alert_out(a: Alert) -> dict[str, Any]:
    return {"id": a.id, "kind": a.kind, "level": a.level, "title": a.title, "body": a.body, "link": a.link,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "read": a.read_at is not None}  # fmt: skip


async def fire(key: str, *, kind: str, title: str, body: str = "", level: str = "warning", link: str | None = None) -> bool:
    """Create the alert unless one with this key exists. Returns True when it is new."""
    async with sessionmaker()() as db:
        if (await db.execute(select(Alert.id).where(Alert.key == key))).first() is not None:
            return False
        alert = Alert(key=key[:200], kind=kind, level=level, title=title[:200], body=body, link=link)
        db.add(alert)
        try:
            await db.commit()
        except IntegrityError:  # another process fired it first
            return False
        out = alert_out(alert)
    log.info("alert: %s", title)
    await events.publish({"type": "alert", **out})
    return True


async def check_budgets(agent_id: int | None) -> None:
    """After a paid call: warn at BUDGET_WARN% and 100% of the company and agent monthly budgets (once a month)."""
    from app.llm.gateway import month_start, spent_this_month  # local: the gateway imports this module

    async with sessionmaker()() as db:
        company = await tenancy.current_row(db)
        agent = await db.get(Agent, agent_id) if agent_id else None
    if company is None:
        return
    warn = int((company.settings_json or {}).get("budget_warn_percent") or DEFAULT_BUDGET_WARN)
    month = month_start().strftime("%Y-%m")
    checks: list[tuple[str, str, float, float]] = [("company", "the company", company.monthly_budget_usd, await spent_this_month())]
    if agent is not None and agent.monthly_budget_usd > 0:
        checks.append((f"agent:{agent.id}", agent.name, agent.monthly_budget_usd, await spent_this_month(agent.id)))
    for scope, who, limit, spent in checks:
        if limit <= 0:
            continue
        pct = spent / limit * 100
        for threshold in sorted({warn, 100}):
            if pct >= threshold:
                over = threshold >= 100
                await fire(
                    f"budget:{scope}:{month}:{threshold}", kind="budget", level="critical" if over else "warning",
                    title=(f"Budget used up for {who}" if over else f"{who.capitalize() if scope == 'company' else who} has used {threshold}% of this month's budget"),
                    body=f"${spent:.2f} of ${limit:.2f} spent this month." + (" AI calls are blocked until you raise it." if over else ""),
                    link="/settings" if scope == "company" else f"/agents/{agent_id}",
                )  # fmt: skip
