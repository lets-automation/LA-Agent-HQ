"""Agent rules shared by the UI, the hire tool and hire approvals: limits, hierarchy, models, tools, schedules."""

from __future__ import annotations

import re
from typing import Any

from croniter import croniter
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm.pricing import known_models
from app.models import Agent, AgentStatus, InboxItem, InboxKind
from app.tools.base import REGISTRY, SERVER_TOOL_NAMES


class AgentRuleError(ValueError):
    """A change breaks a company rule; the message is shown to the user / the proposing agent."""


class AgentSpec(BaseModel):
    """Everything needed to create an agent (hire proposals store this as JSON)."""

    name: str = Field(min_length=2, max_length=60)
    title: str = Field(default="", max_length=120)
    role_description: str = Field(default="", max_length=2000)
    system_prompt: str = Field(min_length=20, max_length=20_000)
    model: str = Field(default="worker", description="chief | worker | cheap (or an exact model id)")
    tools: list[str] = Field(default_factory=list)
    heartbeat_cron: str | None = Field(default=None, description="5-field cron in IST, or empty for on-demand")
    duties: list[dict[str, Any]] = Field(default_factory=list)
    heartbeat_checklist: str = Field(default="", max_length=4000, description="Standing checklist worked through on every heartbeat")
    monthly_budget_usd: float = Field(default=10.0, ge=0, le=1000)
    manager_id: int | None = None
    avatar: str = Field(default="🤖", max_length=16)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(v.split())


def all_tool_names() -> list[str]:
    return sorted(set(REGISTRY) | set(SERVER_TOOL_NAMES))


def resolve_model(value: str) -> str:
    """'chief'/'worker'/'cheap' -> the env model; an exact id must be one we have prices for."""
    s = get_settings()
    tiers = {"chief": s.model_chief, "worker": s.model_worker, "cheap": s.model_cheap}
    if value in tiers:
        return tiers[value]
    if value in known_models() or value in tiers.values():
        return value
    raise AgentRuleError(f"Unknown model {value!r}. Use chief, worker or cheap.")


def validate_cron(expr: str | None) -> str | None:
    expr = (expr or "").strip()
    if not expr:
        return None
    if len(expr.split()) != 5 or not croniter.is_valid(expr):
        raise AgentRuleError(f"{expr!r} isn't a valid schedule. Use 5-field cron, e.g. '0 9 * * *' for 09:00 daily.")
    return expr


MCP_GRANT = re.compile(r"^mcp:[a-z][a-z0-9_]{1,30}$")  # a whole connected app (services/mcp.py)


def validate_tools(tools: list[str]) -> list[str]:
    unknown = sorted(t for t in set(tools) - set(all_tool_names()) if not MCP_GRANT.match(t))
    if unknown:
        raise AgentRuleError(f"Unknown tools: {', '.join(unknown)}.")
    return sorted(set(tools))


def validate_duties(duties: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for d in duties:
        name, instruction = str(d.get("name", "")).strip(), str(d.get("instruction", "")).strip()
        if not name or not instruction:
            raise AgentRuleError("Each duty needs a name and an instruction.")
        out.append({"name": name[:80], "cron": validate_cron(d.get("cron")) or "", "instruction": instruction[:2000]})
        if not out[-1]["cron"]:
            raise AgentRuleError(f"Duty {name!r} needs a schedule.")
    return out


async def _agents(db: AsyncSession) -> dict[int, Agent]:
    return {a.id: a for a in (await db.execute(select(Agent))).scalars()}


def _depth(agents: dict[int, Agent], agent_id: int | None) -> int:
    """Levels below the Board (Board = 0, the Chief = 1)."""
    d, seen = 0, set()
    while agent_id is not None and agent_id in agents and agent_id not in seen:
        seen.add(agent_id)
        d += 1
        agent_id = agents[agent_id].manager_id
    return d


def _height(agents: dict[int, Agent], agent_id: int) -> int:
    """1 for an agent with no reports, +1 per level of reports below it."""
    children = [a.id for a in agents.values() if a.manager_id == agent_id and a.status != AgentStatus.terminated]
    return 1 + max((_height(agents, c) for c in children), default=0)


async def check_manager(db: AsyncSession, agent_id: int | None, manager_id: int | None) -> None:
    """Raise if `manager_id` can't manage `agent_id` (None = a new agent): missing, cycle, or too deep."""
    if manager_id is None:
        return
    agents = await _agents(db)
    manager = agents.get(manager_id)
    if manager is None or manager.status == AgentStatus.terminated:
        raise AgentRuleError("That manager doesn't exist.")
    if agent_id is not None:
        cur: int | None = manager_id
        while cur is not None:
            if cur == agent_id:
                raise AgentRuleError("An agent can't report to itself or to someone who reports to it.")
            cur = agents[cur].manager_id if cur in agents else None
    height = _height(agents, agent_id) if agent_id is not None else 1
    limit = get_settings().max_hierarchy_depth
    if _depth(agents, manager_id) + height > limit:
        raise AgentRuleError(f"That would make the org chart deeper than {limit} levels.")


async def active_count(db: AsyncSession) -> int:
    q = select(func.count()).select_from(Agent).where(Agent.status != AgentStatus.terminated)
    return int((await db.execute(q)).scalar_one())


async def name_taken(db: AsyncSession, name: str, except_id: int | None = None) -> bool:
    q = select(Agent.id).where(func.lower(Agent.name) == name.lower())
    if except_id is not None:
        q = q.where(Agent.id != except_id)
    return (await db.execute(q)).first() is not None


async def validate_spec(db: AsyncSession, spec: AgentSpec) -> AgentSpec:
    """Check a new-agent spec against every rule; returns it normalised (model id resolved)."""
    if await active_count(db) >= get_settings().max_agents:
        raise AgentRuleError(f"The company already has {get_settings().max_agents} agents (the limit). Retire one first.")
    if await name_taken(db, spec.name):
        raise AgentRuleError(f"There is already an agent called {spec.name}.")
    await check_manager(db, None, spec.manager_id)
    return spec.model_copy(update={
        "model": resolve_model(spec.model),
        "tools": validate_tools(spec.tools),
        "heartbeat_cron": validate_cron(spec.heartbeat_cron),
        "duties": validate_duties(spec.duties),
    })  # fmt: skip


async def create_agent(db: AsyncSession, spec: AgentSpec, created_by: str) -> Agent:
    """Create an agent after validating the spec (caller commits)."""
    spec = await validate_spec(db, spec)
    agent = Agent(**spec.model_dump(), created_by=created_by)
    db.add(agent)
    await db.flush()
    from app.services import revisions  # version 1 of the agent's config (local import: revisions uses this module)

    await revisions.record(db, agent, None, changed_by=created_by[:40], reason="Created")
    return agent


async def notify(db: AsyncSession, agent_id: int, kind: InboxKind, body: str, ref_id: int | None = None) -> InboxItem:
    """Drop an item in an agent's inbox. The agent is woken after the caller's `commit_and_wake(db)`."""
    item = InboxItem(agent_id=agent_id, kind=kind, body=body, ref_id=ref_id)
    db.add(item)
    await db.flush()
    db.info.setdefault("wake", set()).add(agent_id)
    return item


ROSTER_MAX_CHARS = 5000


async def roster_text(db: AsyncSession, viewer_id: int | None) -> str:
    """The live team as an org tree, for every agent's system context (so agents delegate to people who exist
    and don't propose hiring someone the company already has)."""
    from app.models import Task, TaskStatus  # local: keep this module's import surface small

    agents = {a.id: a for a in (await db.execute(select(Agent).where(Agent.status != AgentStatus.terminated))).scalars()}
    open_tasks = dict((await db.execute(
        select(Task.assignee_agent_id, func.count()).where(Task.status.in_((TaskStatus.todo, TaskStatus.in_progress, TaskStatus.review,
                                                                            TaskStatus.blocked)))
        .group_by(Task.assignee_agent_id))).all())  # fmt: skip
    children: dict[int | None, list[Agent]] = {}
    for a in agents.values():
        parent = a.manager_id if a.manager_id in agents else None
        children.setdefault(parent, []).append(a)
    lines: list[str] = []

    def walk(parent: int | None, depth: int) -> None:
        for a in sorted(children.get(parent, []), key=lambda x: (not x.is_chief, x.name)):
            bits = [a.title or "agent"]
            if a.status != AgentStatus.active:
                bits.append(a.status.value.upper())
            if open_tasks.get(a.id):
                bits.append(f"{open_tasks[a.id]} open task(s)")
            role = " ".join((a.role_description or "").split())[:140]
            you = " (you)" if a.id == viewer_id else ""
            lines.append(f"{'  ' * depth}- {a.name}{you}: {', '.join(bits)}" + (f". {role}" if role else ""))
            walk(a.id, depth + 1)

    walk(None, 0)
    text = "\n".join(lines)
    if len(text) > ROSTER_MAX_CHARS:
        text = text[:ROSTER_MAX_CHARS] + "\n… (call team_list for the full team)"
    viewer = agents.get(viewer_id) if viewer_id else None
    lead = ("\n\nAs the Chief: when the Board asks for something that needs more than one specialist, plan it with "
            "mission_start (parallel steps, dependencies, a hire if nobody fits) instead of doing everything yourself; "
            "for a quick question just answer." if viewer is not None and viewer.is_chief else "")  # fmt: skip
    return (
        "Your team right now (the Board is at the top; indentation = reports to). Use these exact names when assigning "
        "tasks or messaging, and check here before proposing a hire: only hire for a skill nobody below has.\n" + text + lead
    )
