"""Agents: list, profile, create (the Board hires directly), edit, pause/resume, retire; tool + model catalogs."""

from __future__ import annotations

from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.config import get_settings
from app.db.session import get_db
from app.llm.gateway import month_start
from app.models import Agent, AgentRevision, AgentStatus, InboxItem, LLMUsage, Run, RunStatus, User
from app.runtime.queue import commit_and_wake, enqueue_run
from app.services import mcp as mcp_svc
from app.services import revisions
from app.services import skills as skills_svc
from app.services import work as work_svc
from app.services.agents import (
    AgentRuleError,
    AgentSpec,
    all_tool_names,
    check_manager,
    create_agent,
    name_taken,
    resolve_model,
    validate_cron,
    validate_duties,
    validate_tools,
)
from app.tools.base import REGISTRY

router = APIRouter(prefix="/api", tags=["agents"])

SERVER_TOOL_INFO = {
    "web_search": ("Search the web (Anthropic server tool).", "read"),
    "web_fetch": ("Read a web page by URL (Anthropic server tool).", "read"),
}


class AgentPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    title: str | None = Field(default=None, max_length=120)
    role_description: str | None = Field(default=None, max_length=2000)
    system_prompt: str | None = Field(default=None, min_length=20, max_length=20_000)
    model: str | None = None
    tools: list[str] | None = None
    heartbeat_cron: str | None = None
    duties: list[dict[str, Any]] | None = None
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=1000)
    manager_id: int | None = None
    status: AgentStatus | None = None
    avatar: str | None = Field(default=None, max_length=16)
    skills: list[int] | None = None
    heartbeat_checklist: str | None = Field(default=None, max_length=4000)


async def _spend_by_agent(db: AsyncSession) -> dict[int, float]:
    since = month_start().astimezone(timezone.utc)
    rows = await db.execute(
        select(LLMUsage.agent_id, func.sum(LLMUsage.cost_usd)).where(LLMUsage.created_at >= since).group_by(LLMUsage.agent_id)
    )
    return {aid: float(total or 0) for aid, total in rows.all() if aid is not None}


async def _activity(db: AsyncSession) -> tuple[set[int], dict[int, int]]:
    """Agents with a run in progress, and unread inbox counts."""
    working = {aid for (aid,) in (await db.execute(select(Run.agent_id).where(Run.status == RunStatus.running).distinct())).all()}
    rows = await db.execute(select(InboxItem.agent_id, func.count()).where(InboxItem.read.is_(False)).group_by(InboxItem.agent_id))
    return working, {aid: int(n) for aid, n in rows.all()}


def agent_out(a: Agent, agents: dict[int, Agent], spent: dict[int, float], *, full: bool = False,
              working: set[int] | None = None, unread: dict[int, int] | None = None) -> dict[str, Any]:  # fmt: skip
    manager = agents.get(a.manager_id) if a.manager_id else None
    out: dict[str, Any] = {
        "id": a.id, "name": a.name, "title": a.title, "avatar": a.avatar, "role_description": a.role_description,
        "model": a.model, "status": a.status.value, "is_chief": a.is_chief,
        "manager_id": a.manager_id, "manager_name": manager.name if manager else None,
        "heartbeat_cron": a.heartbeat_cron, "duties": a.duties or [], "tools": a.tools or [],
        "monthly_budget_usd": a.monthly_budget_usd, "spent_usd": round(spent.get(a.id, 0.0), 4),
        "last_run_at": a.last_run_at.isoformat() if a.last_run_at else None,
        "created_by": a.created_by, "created_at": a.created_at.isoformat() if a.created_at else None,
        "reports": sorted(x.id for x in agents.values() if x.manager_id == a.id and x.status != AgentStatus.terminated),
        "working": a.id in (working or set()), "unread_inbox": (unread or {}).get(a.id, 0),
    }  # fmt: skip
    if full:
        out |= {"system_prompt": a.system_prompt, "skills": a.skills or [], "heartbeat_checklist": a.heartbeat_checklist or ""}
    return out


async def _load(db: AsyncSession) -> dict[int, Agent]:
    return {a.id: a for a in (await db.execute(select(Agent).order_by(Agent.id))).scalars()}


@router.get("/agents")
async def list_agents(include_terminated: bool = False, _user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:  # fmt: skip
    agents, spent = await _load(db), await _spend_by_agent(db)
    working, unread = await _activity(db)
    return [agent_out(a, agents, spent, working=working, unread=unread) for a in agents.values()
            if include_terminated or a.status != AgentStatus.terminated]  # fmt: skip


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    agents = await _load(db)
    if agent_id not in agents:
        raise HTTPException(404, "Agent not found.")
    working, unread = await _activity(db)
    return agent_out(agents[agent_id], agents, await _spend_by_agent(db), full=True, working=working, unread=unread)


@router.get("/agents/{agent_id}/inbox")
async def inbox(agent_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    items = (await db.execute(select(InboxItem).where(InboxItem.agent_id == agent_id).order_by(InboxItem.id.desc()).limit(50))).scalars()
    return [{"id": i.id, "kind": i.kind.value, "body": i.body, "ref_id": i.ref_id, "read": i.read,
             "created_at": i.created_at.isoformat() if i.created_at else None} for i in items]  # fmt: skip


@router.get("/agents/{agent_id}/work")
async def work(agent_id: int, limit: int = Query(default=100, ge=1, le=300), user: User = Depends(current_user),
               db: AsyncSession = Depends(get_db)) -> dict[str, Any]:  # fmt: skip
    """Work & progress: what this agent was asked (tasks, duties, your chats), what it delivered, done or not."""
    agent = await db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(404, "Agent not found.")
    return await work_svc.agent_work(db, agent, user, limit=limit)


@router.post("/agents/{agent_id}/run", status_code=202)
async def run_now(agent_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Wake an agent now (it works on its inbox/open tasks; with nothing to do the run is skipped for free)."""
    agent = await db.get(Agent, agent_id)
    if agent is None or agent.status != AgentStatus.active:
        raise HTTPException(400, "Only active agents can be woken.")
    run_id = await enqueue_run(agent_id, "manual")
    return {"run_id": run_id, "queued": run_id is not None}


@router.post("/agents", status_code=201)
async def create(spec: AgentSpec, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The Board adds an agent directly (no approval step needed: the Board is the approver)."""
    try:
        agent = await create_agent(db, spec, created_by=f"human:{admin.id}")
    except AgentRuleError as exc:
        raise HTTPException(400, str(exc)) from exc
    await db.commit()
    agents = await _load(db)
    return agent_out(agents[agent.id], agents, {}, full=True)


@router.patch("/agents/{agent_id}")
async def update(agent_id: int, body: AgentPatch, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    agent = await db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(404, "Agent not found.")
    changes = body.model_dump(exclude_unset=True)
    before = revisions.snapshot(agent)
    try:
        if "name" in changes:
            changes["name"] = " ".join(changes["name"].split())
            if await name_taken(db, changes["name"], except_id=agent.id):
                raise AgentRuleError(f"There is already an agent called {changes['name']}.")
        if "model" in changes:
            changes["model"] = resolve_model(changes["model"])
        if "tools" in changes:
            changes["tools"] = validate_tools(changes["tools"] or [])
        if "heartbeat_cron" in changes:
            changes["heartbeat_cron"] = validate_cron(changes["heartbeat_cron"])
        if "duties" in changes:
            changes["duties"] = validate_duties(changes["duties"] or [])
        if "skills" in changes:
            try:
                changes["skills"] = await skills_svc.valid_ids(db, changes["skills"] or [])
            except skills_svc.SkillError as exc:
                raise AgentRuleError(str(exc)) from exc
        if "manager_id" in changes:
            if agent.is_chief and changes["manager_id"] is not None:
                raise AgentRuleError("The Chief reports to the Board.")
            await check_manager(db, agent.id, changes["manager_id"])
        if changes.get("status") == AgentStatus.terminated and agent.is_chief:
            raise AgentRuleError("The Chief can't be retired.")
    except AgentRuleError as exc:
        raise HTTPException(400, str(exc)) from exc
    for k, v in changes.items():
        setattr(agent, k, v)
    if changes.get("status") == AgentStatus.terminated:  # reports move up to the retired agent's manager
        for report in (await db.execute(select(Agent).where(Agent.manager_id == agent.id))).scalars():
            report.manager_id = agent.manager_id
    await revisions.record(db, agent, before, changed_by=f"user:{_admin.id}", reason="Edited in the app")
    await commit_and_wake(db)  # also re-runs quality checks when the setup changed
    agents = await _load(db)
    return agent_out(agents[agent.id], agents, await _spend_by_agent(db), full=True)


@router.get("/tools")
async def tool_catalog(_user: User = Depends(current_user)) -> list[dict[str, str]]:
    out = []
    for name in all_tool_names():
        if name in REGISTRY:
            t = REGISTRY[name]
            out.append({"name": name, "description": t.description, "side_effect": t.side_effect})
        else:
            desc, effect = SERVER_TOOL_INFO[name]
            out.append({"name": name, "description": desc, "side_effect": effect})
    for server in (await mcp_svc.servers(force=True)).values():  # connected apps: granted as a whole
        n = len([t for t in server.tools or [] if mcp_svc.policy_for(server, t["name"]) != "off"])
        out.append({"name": f"{mcp_svc.AGENT_TOOL_PREFIX}{server.slug}", "side_effect": "app",
                    "description": f"Connected app {server.label}: {n} tool(s); actions marked 'ask' wait for approval."})  # fmt: skip
    return out


@router.get("/models")
async def model_catalog(_user: User = Depends(current_user)) -> list[dict[str, str]]:
    s = get_settings()
    return [
        {"tier": "chief", "model": s.model_chief, "label": "Chief — deepest reasoning"},
        {"tier": "worker", "model": s.model_worker, "label": "Worker — most tasks"},
        {"tier": "cheap", "model": s.model_cheap, "label": "Cheap — simple, high-volume"},
    ]


@router.get("/agents/{agent_id}/revisions")
async def list_revisions(agent_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    """Config history, newest first."""
    if await db.get(Agent, agent_id) is None:
        raise HTTPException(404, "Agent not found.")
    rows = (await db.execute(select(AgentRevision).where(AgentRevision.agent_id == agent_id)
                             .order_by(AgentRevision.version.desc()).limit(200))).scalars()  # fmt: skip
    return [revisions.revision_out(r) for r in rows]


@router.post("/agents/{agent_id}/revisions/{version}/restore")
async def restore_revision(agent_id: int, version: int, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Put an old version of the agent's setup back (saved as a new version, so it can be undone too)."""
    agent = await db.get(Agent, agent_id)
    rev = (await db.execute(select(AgentRevision).where(AgentRevision.agent_id == agent_id, AgentRevision.version == version))).scalars().first()
    if agent is None or rev is None:
        raise HTTPException(404, "Version not found.")
    try:
        new = await revisions.restore(db, agent, rev, changed_by=f"user:{admin.id}")
    except AgentRuleError as exc:
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    agents = await _load(db)
    return {"agent": agent_out(agents[agent.id], agents, await _spend_by_agent(db), full=True),
            "revision": revisions.revision_out(new) if new else None}  # fmt: skip
