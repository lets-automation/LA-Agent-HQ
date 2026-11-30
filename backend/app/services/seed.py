"""First-run setup: the Company row and the starter agents from `config/company_template.yaml`."""

from __future__ import annotations

import logging
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import tenancy
from app.models import DEFAULT_MISSION, Agent, Company

log = logging.getLogger(__name__)


def model_for(tier: str) -> str:
    """Map a template tier (chief|worker|cheap) or a literal model id to a model id."""
    s = get_settings()
    return {"chief": s.model_chief, "worker": s.model_worker, "cheap": s.model_cheap}.get(tier, tier)


def load_template() -> list[dict[str, Any]]:
    with open(get_settings().config_path / "company_template.yaml", encoding="utf-8") as f:
        return list(yaml.safe_load(f)["agents"])


async def ensure_company(db: AsyncSession) -> Company:
    """The primary Company row (the founder's own; created on first start)."""
    company = (await db.execute(select(Company).order_by(Company.id))).scalars().first()
    if company is None:
        s = get_settings()
        company = Company(name=s.company_name, mission=DEFAULT_MISSION, monthly_budget_usd=s.monthly_budget_usd, settings_json={})
        db.add(company)
        await db.commit()
        log.info("Created company %r", s.company_name)
    tenancy.remember_primary(company.id)
    return company


async def seed_agents(db: AsyncSession, template: list[dict[str, Any]] | None = None) -> int:
    """Create the starter agents in the current company if it has none yet. Returns how many were created."""
    if (await db.execute(select(Agent.id))).first() is not None:
        return 0
    specs = template if template is not None else load_template()
    by_name: dict[str, Agent] = {}
    for spec in specs:
        agent = Agent(
            name=spec["name"],
            title=spec.get("title", ""),
            role_description=spec.get("role_description", ""),
            system_prompt=spec.get("system_prompt", "").strip(),
            model=model_for(spec.get("model", "worker")),
            tools=list(spec.get("tools", [])),
            skills=list(spec.get("skills", [])),
            heartbeat_cron=spec.get("heartbeat_cron") or None,
            duties=list(spec.get("duties", [])),
            monthly_budget_usd=float(spec.get("monthly_budget_usd", 10)),
            is_chief=bool(spec.get("is_chief", False)),
            avatar=spec.get("avatar", "🤖"),
            created_by="seed",
        )
        db.add(agent)
        by_name[agent.name] = agent
    await db.flush()
    for spec in specs:
        manager = spec.get("manager")
        if manager:
            by_name[spec["name"]].manager_id = by_name[manager].id
    await db.commit()
    log.info("Seeded %d starter agents", len(specs))
    return len(specs)


async def get_chief(db: AsyncSession) -> Agent | None:
    return (await db.execute(select(Agent).where(Agent.is_chief.is_(True)).order_by(Agent.id))).scalars().first()
