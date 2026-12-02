"""Agent config history: every change to an agent's setup is saved as a numbered version and can be restored."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, AgentRevision
from app.services.agents import AgentRuleError, check_manager, name_taken, validate_cron, validate_duties, validate_tools

# Config fields that are versioned (status/pause is operational, not config).
FIELDS = ("name", "title", "role_description", "system_prompt", "model", "tools", "skills", "heartbeat_cron", "duties",
          "heartbeat_checklist", "monthly_budget_usd", "manager_id", "avatar")  # fmt: skip


# Changes that can change how well the agent works -> its quality checks re-run.
QUALITY_FIELDS = {"system_prompt", "model", "tools", "skills"}


def snapshot(agent: Agent) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in FIELDS:
        v = getattr(agent, f)
        out[f] = list(v) if isinstance(v, list) else v
    return out


async def _next_version(db: AsyncSession, agent_id: int) -> int:
    current = (await db.execute(select(func.max(AgentRevision.version)).where(AgentRevision.agent_id == agent_id))).scalar()
    return int(current or 0) + 1


async def record(db: AsyncSession, agent: Agent, before: dict[str, Any] | None, *, changed_by: str, reason: str = "") -> AgentRevision | None:
    """Save the agent's current config as a new version (caller commits). `before` = snapshot taken before the
    change (None for a brand-new agent). Nothing is saved when nothing changed."""
    await db.flush()
    after = snapshot(agent)
    if before is None:
        rev = AgentRevision(agent_id=agent.id, version=await _next_version(db, agent.id), changed_by=changed_by,
                            reason=reason or "Created", changes={}, snapshot=after)  # fmt: skip
        db.add(rev)
        await db.flush()
        return rev
    changes = {f: {"old": before.get(f), "new": after[f]} for f in FIELDS if before.get(f) != after[f]}
    if not changes:
        return None
    version = await _next_version(db, agent.id)
    if version == 1:  # agents from before history existed: keep their original setup as version 1
        db.add(AgentRevision(agent_id=agent.id, version=1, changed_by="system", reason="Setup before history was kept",
                             changes={}, snapshot=before))  # fmt: skip
        version = 2
    rev = AgentRevision(agent_id=agent.id, version=version, changed_by=changed_by, reason=reason, changes=changes, snapshot=after)
    db.add(rev)
    if set(changes) & QUALITY_FIELDS:  # quality checks re-run after commit (services/quality.schedule_auto_check)
        db.info.setdefault("agent_changed", set()).add(agent.id)
    await db.flush()
    return rev


async def restore(db: AsyncSession, agent: Agent, rev: AgentRevision, *, changed_by: str) -> AgentRevision | None:
    """Put an old version back (re-validated against today's rules). Recorded as a new version."""
    before = snapshot(agent)
    target = {f: rev.snapshot.get(f, before[f]) for f in FIELDS}
    if target["name"] != agent.name and await name_taken(db, target["name"], except_id=agent.id):
        raise AgentRuleError(f"Another agent is now called {target['name']}; rename it first.")
    target["tools"] = validate_tools(target["tools"] or [])
    target["heartbeat_cron"] = validate_cron(target["heartbeat_cron"])
    target["duties"] = validate_duties(target["duties"] or [])
    alive = set(await _alive_skills(db))  # skills deleted/archived since then are dropped
    target["skills"] = [int(i) for i in (target["skills"] or []) if str(i).isdigit() and int(i) in alive]
    if agent.is_chief:
        target["manager_id"] = None
    elif target["manager_id"] != agent.manager_id:
        manager = await db.get(Agent, target["manager_id"]) if target["manager_id"] else None
        if target["manager_id"] and manager is None:
            target["manager_id"] = agent.manager_id  # old manager was removed: keep the current one
        else:
            await check_manager(db, agent.id, target["manager_id"])
    for f, v in target.items():
        setattr(agent, f, v)
    return await record(db, agent, before, changed_by=changed_by, reason=f"Restored version {rev.version}")


async def _alive_skills(db: AsyncSession) -> list[int]:
    from app.models import Skill

    return [i for (i,) in (await db.execute(select(Skill.id).where(Skill.archived.is_(False)))).all()]


def revision_out(rev: AgentRevision) -> dict[str, Any]:
    return {"id": rev.id, "version": rev.version, "changed_by": rev.changed_by, "reason": rev.reason, "changes": rev.changes,
            "created_at": rev.created_at.isoformat() if rev.created_at else None}  # fmt: skip
