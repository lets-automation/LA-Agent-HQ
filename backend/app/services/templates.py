"""Company templates: export a whole AI team (agents, skills, routines, quality checks, connected apps, company
notes) as JSON, and create a new company from a template, from the built-in starter team, or blank.

Secrets are never part of a template: connected apps only carry `${ENV_VAR}` references, API keys are not
exported, and no data (leads, chats, tasks, files) is copied. A template is a team setup, not a backup.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import tenancy
from app.models import Agent, AgentStatus, Company, EvalCase, McpServer, Memory, MemoryScope, Routine, Skill, SkillVersion
from app.services import revisions
from app.services.agents import MCP_GRANT, AgentRuleError, validate_cron, validate_duties
from app.services.engines import tier_of
from app.services.seed import load_template, model_for, seed_agents
from app.tools.base import REGISTRY, SERVER_TOOL_NAMES

FORMAT = "la-agent-hq/company-template"
VERSION = 1
KEY_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")


def key_env_problem(name: str | None) -> str | None:
    """Why a client company's API-key variable name can't be used (None = fine)."""
    from app.config import is_protected_env

    if not KEY_ENV_RE.match(name or ""):
        return "Name the .env variable that holds this company's Anthropic API key, e.g. ACME_ANTHROPIC_API_KEY."
    if is_protected_env(name or ""):
        return f"{name} is one of the app's own settings. Give the client company its own variable, e.g. ACME_ANTHROPIC_API_KEY."
    return None


class TemplateError(ValueError):
    """Plain-language problem with a template or a new company."""


# --------------------------------------------------------------------------------------------- export


async def export_company(db: AsyncSession, company: Company) -> dict[str, Any]:
    """The current company's team setup as a template (call inside `use_company(company.id)`)."""
    agents = list((await db.execute(select(Agent).where(Agent.status != AgentStatus.terminated).order_by(Agent.id))).scalars())
    names = {a.id: a.name for a in agents}
    skills = list((await db.execute(select(Skill).where(Skill.archived.is_(False)).order_by(Skill.name))).scalars())
    skill_names = {s.id: s.name for s in skills}
    skill_out = []
    for s in skills:
        v = (await db.execute(select(SkillVersion).where(SkillVersion.skill_id == s.id, SkillVersion.version == s.current_version))).scalars().first()
        if v is not None:
            skill_out.append({"name": s.name, "description": s.description, "instructions": v.instructions, "test_inputs": v.test_inputs or [],
                              "company_wide": s.company_wide})
    routines = (await db.execute(select(Routine).order_by(Routine.id))).scalars()
    checks = (await db.execute(select(EvalCase).order_by(EvalCase.id))).scalars()
    apps = (await db.execute(select(McpServer).order_by(McpServer.id))).scalars()
    notes = (await db.execute(select(Memory).where(Memory.scope == MemoryScope.company).order_by(Memory.id))).scalars()
    settings = company.settings_json or {}
    return {
        "format": FORMAT, "version": VERSION,
        "company": {"name": company.name, "mission": company.mission, "monthly_budget_usd": company.monthly_budget_usd,
                    "settings": {k: settings[k] for k in ("followups", "http_allowlist") if k in settings}},
        "agents": [{"name": a.name, "title": a.title, "role_description": a.role_description, "system_prompt": a.system_prompt,
                    "model": tier_of(a.model), "tools": list(a.tools or []), "skills": [skill_names[i] for i in (a.skills or []) if i in skill_names],
                    "heartbeat_cron": a.heartbeat_cron, "duties": list(a.duties or []), "monthly_budget_usd": a.monthly_budget_usd,
                    "heartbeat_checklist": a.heartbeat_checklist or "",
                    "manager": names.get(a.manager_id), "avatar": a.avatar, "is_chief": a.is_chief} for a in agents],
        "skills": skill_out,
        "routines": [{"name": r.name, "instruction": r.instruction, "agent": names.get(r.agent_id), "cron": r.cron,
                      "priority": r.priority, "skip_if_open": r.skip_if_open} for r in routines if names.get(r.agent_id)],
        "checks": [{"agent": names[c.agent_id], "name": c.name, "prompt": c.prompt, "criteria": c.criteria} for c in checks if c.agent_id in names],
        "apps": [{"slug": m.slug, "label": m.label, "transport": m.transport, "url": m.url, "command": m.command, "args": m.args or [],
                  "headers": m.headers or {}, "env": m.env or {}, "policies": m.policies or {}} for m in apps],
        "memory": [{"key": n.key, "content": n.content} for n in notes],
    }  # fmt: skip


# --------------------------------------------------------------------------------------------- import


def _check(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise TemplateError("That file isn't an LA Agent HQ company template.")
    if int(data.get("version") or 0) > VERSION:
        raise TemplateError("This template was made by a newer version of LA Agent HQ.")
    agents = data.get("agents") or []
    if not isinstance(agents, list) or not agents:
        raise TemplateError("The template has no agents.")
    if len(agents) > get_settings().max_agents:
        raise TemplateError(f"The template has {len(agents)} agents; the limit is {get_settings().max_agents}.")
    return data


async def _import(db: AsyncSession, data: dict[str, Any]) -> list[str]:
    """Create everything from a template inside the current (new, empty) company. Returns warnings."""
    warnings: list[str] = []
    known_tools = set(REGISTRY) | set(SERVER_TOOL_NAMES)

    skill_ids: dict[str, int] = {}
    for s in data.get("skills") or []:
        name = " ".join(str(s.get("name") or "").split())[:80]
        if not name or not str(s.get("instructions") or "").strip():
            continue
        skill = Skill(name=name, description=str(s.get("description") or "")[:300], current_version=1, created_by="template",
                      company_wide=bool(s.get("company_wide")))
        db.add(skill)
        await db.flush()
        db.add(SkillVersion(skill_id=skill.id, version=1, instructions=str(s["instructions"]).strip(),
                            test_inputs=list(s.get("test_inputs") or [])[:10], changed_by="template", note="From template"))  # fmt: skip
        skill_ids[name] = skill.id

    specs = list(data["agents"])
    if not any(a.get("is_chief") for a in specs):
        specs[0] = {**specs[0], "is_chief": True}
        warnings.append(f"No Chief in the template: {specs[0].get('name')} is the Chief.")
    chief_seen = False
    by_name: dict[str, Agent] = {}
    for spec in sorted(specs, key=lambda a: not a.get("is_chief")):  # the Chief first
        name = " ".join(str(spec.get("name") or "").split())[:60]
        if len(name) < 2 or name in by_name:
            warnings.append(f"Skipped an agent with a missing or duplicate name ({name or 'blank'}).")
            continue
        tools = [t for t in spec.get("tools") or [] if t in known_tools or MCP_GRANT.match(str(t))]
        dropped = sorted(set(spec.get("tools") or []) - set(tools))
        if dropped:
            warnings.append(f"{name}: tools not available here were left out ({', '.join(map(str, dropped))}).")
        try:
            cron = validate_cron(spec.get("heartbeat_cron") or None)
            duties = validate_duties(list(spec.get("duties") or []))
        except AgentRuleError as exc:
            cron, duties = None, []
            warnings.append(f"{name}: schedule left out ({exc}).")
        is_chief = bool(spec.get("is_chief")) and not chief_seen
        chief_seen = chief_seen or is_chief
        agent = Agent(name=name, title=str(spec.get("title") or "")[:120], role_description=str(spec.get("role_description") or "")[:2000],
                      system_prompt=str(spec.get("system_prompt") or f"You are {name}.").strip()[:20_000],
                      model=model_for(str(spec.get("model") or "worker")), tools=sorted(set(tools)),
                      skills=[skill_ids[s] for s in spec.get("skills") or [] if s in skill_ids], heartbeat_cron=cron, duties=duties,
                      heartbeat_checklist=str(spec.get("heartbeat_checklist") or "")[:4000],
                      monthly_budget_usd=float(spec.get("monthly_budget_usd") or 10), is_chief=is_chief,
                      avatar=str(spec.get("avatar") or "🤖")[:16], created_by="template")  # fmt: skip
        db.add(agent)
        by_name[name] = agent
    await db.flush()
    chief = next((a for a in by_name.values() if a.is_chief), None)
    for spec in specs:
        agent = by_name.get(" ".join(str(spec.get("name") or "").split())[:60])
        if agent is None or agent.is_chief:
            continue
        manager = by_name.get(str(spec.get("manager") or ""))
        agent.manager_id = (manager or chief).id if (manager or chief) and (manager or chief) is not agent else None
    await db.flush()
    for agent in by_name.values():
        await revisions.record(db, agent, None, changed_by="template", reason="Created from template")

    for r in data.get("routines") or []:
        agent = by_name.get(str(r.get("agent") or ""))
        if agent is None:
            continue
        try:
            cron = validate_cron(r.get("cron") or None)
        except AgentRuleError:
            cron = None
        db.add(Routine(name=str(r.get("name") or "Routine")[:120], instruction=str(r.get("instruction") or "").strip() or "Do the routine.",
                       agent_id=agent.id, cron=cron, priority=str(r.get("priority") or "medium"), skip_if_open=bool(r.get("skip_if_open", True)),
                       created_by="template"))  # fmt: skip
    for c in data.get("checks") or []:
        agent = by_name.get(str(c.get("agent") or ""))
        if agent and c.get("prompt") and c.get("criteria"):
            db.add(EvalCase(agent_id=agent.id, name=str(c.get("name") or "Check")[:120], prompt=str(c["prompt"]), criteria=str(c["criteria"]),
                            created_by="template"))  # fmt: skip
    from app.services.mcp import SLUG_RE, McpError, check_secret_refs

    for m in data.get("apps") or []:
        slug = str(m.get("slug") or "")
        try:
            if not SLUG_RE.match(slug):
                raise McpError(f"bad short name {slug!r}")
            headers, env = check_secret_refs(m.get("headers") or {}, "Header"), check_secret_refs(m.get("env") or {}, "Variable")
        except McpError as exc:
            warnings.append(f"Connected app {m.get('label') or slug} left out: {exc}")
            continue
        stdio = m.get("transport") == "stdio"
        if stdio:  # a template file must never bring a command to run on this server
            warnings.append(f"Connected app {m.get('label') or slug}: its command wasn't imported. Set it in Settings → Plugins → Connected apps.")
        if m.get("policies"):
            warnings.append(f"Connected app {m.get('label') or slug}: tool permissions reset to 'ask' (review them before allowing).")
        db.add(McpServer(slug=slug, label=str(m.get("label") or slug)[:120], transport="stdio" if stdio else "http",
                         url=None if stdio else m.get("url"), command=None, args=[], headers=headers, env=env,
                         policies={}, last_error="Imported: check the settings, then click Refresh to connect."))  # fmt: skip
    for n in data.get("memory") or []:
        if n.get("key") and n.get("content"):
            db.add(Memory(scope=MemoryScope.company, key=str(n["key"])[:200], content=str(n["content"])[:2000], source="human"))
    return warnings


async def create_company(db: AsyncSession, *, name: str, mission: str = "", key_env: str, start: str = "starter",
                         template: dict[str, Any] | None = None, monthly_budget_usd: float | None = None) -> tuple[Company, list[str]]:  # fmt: skip
    """A new (client) company: its own data, its own API key (`key_env` names the .env variable)."""
    name = " ".join(name.split())
    if len(name) < 2:
        raise TemplateError("Give the company a name.")
    if problem := key_env_problem(key_env):
        raise TemplateError(problem)
    if (await db.execute(select(Company.id).where(Company.name == name))).first():
        raise TemplateError(f"There is already a company called {name}.")
    data = _check(template) if start == "template" else None
    base = (data or {}).get("company") or {}
    company = Company(name=name, mission=(mission or base.get("mission") or "").strip() or f"Grow {name}.",
                      monthly_budget_usd=float(monthly_budget_usd or base.get("monthly_budget_usd") or 20),
                      settings_json={**(base.get("settings") or {}), "anthropic_key_env": key_env})  # fmt: skip
    db.add(company)
    await db.flush()
    warnings: list[str] = []
    with tenancy.use_company(company.id):
        if data is not None:
            warnings = await _import(db, data)
        elif start == "starter":
            await db.commit()
            await seed_agents(db)
        else:  # blank: just a Chief, so the company can be chatted with and can hire
            chief = next((a for a in load_template() if a.get("is_chief")), None)
            await _import(db, {"format": FORMAT, "version": VERSION, "agents": [chief or {"name": "Chief", "is_chief": True}]})
        await db.commit()
    return company, warnings

