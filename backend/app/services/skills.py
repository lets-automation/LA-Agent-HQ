"""Skills library: reusable, versioned instruction packs (e.g. "Gujarati WhatsApp follow-up") that the Board
attaches to agents. Every edit of the instructions or test inputs is a new version (restorable), and saved test
inputs can be run against a version to see how the skill behaves before agents use it."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import tenancy
from app.db.base import utcnow
from app.models import Agent, Skill, SkillVersion

CONTEXT_MAX_CHARS = 12_000
MAX_TEST_INPUTS = 10
TESTS_PER_RUN = 5


class SkillError(ValueError):
    """Plain-language problem."""


def clean_inputs(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    out = []
    for i, it in enumerate(items or []):
        text = str(it.get("input") or "").strip()
        if text:
            out.append({"name": (str(it.get("name") or "").strip() or f"Test {i + 1}")[:80], "input": text[:4000]})
    if len(out) > MAX_TEST_INPUTS:
        raise SkillError(f"Keep it to {MAX_TEST_INPUTS} test inputs.")
    return out


async def current(db: AsyncSession, skill: Skill) -> SkillVersion:
    v = (await db.execute(select(SkillVersion).where(SkillVersion.skill_id == skill.id, SkillVersion.version == skill.current_version))).scalars().first()
    if v is None:
        raise SkillError(f"{skill.name} has no saved version.")
    return v


async def create(db: AsyncSession, *, name: str, description: str, instructions: str, test_inputs: list[dict[str, Any]], by: str) -> Skill:
    name = " ".join(name.split())
    if (await db.execute(select(Skill.id).where(Skill.name == name))).first():
        raise SkillError(f"There is already a skill called {name}.")
    skill = Skill(name=name, description=description.strip(), current_version=1, created_by=by)
    db.add(skill)
    await db.flush()
    db.add(SkillVersion(skill_id=skill.id, version=1, instructions=instructions.strip(), test_inputs=clean_inputs(test_inputs),
                        changed_by=by, note="Created"))  # fmt: skip
    await db.flush()
    return skill


async def save_version(db: AsyncSession, skill: Skill, *, instructions: str, test_inputs: list[dict[str, Any]], by: str, note: str = "") -> SkillVersion | None:
    """New version if the instructions or test inputs changed (None = nothing changed)."""
    cur = await current(db, skill)
    inputs = clean_inputs(test_inputs)
    if cur.instructions == instructions.strip() and cur.test_inputs == inputs:
        return None
    v = SkillVersion(skill_id=skill.id, version=skill.current_version + 1, instructions=instructions.strip(), test_inputs=inputs,
                     changed_by=by, note=note.strip()[:300])  # fmt: skip
    db.add(v)
    skill.current_version = v.version
    skill.updated_at = utcnow()
    await db.flush()
    for agent in (await db.execute(select(Agent))).scalars():  # agents using it get their quality checks re-run
        if skill.company_wide or skill.id in [int(i) for i in (agent.skills or []) if str(i).isdigit()]:
            db.info.setdefault("agent_changed", set()).add(agent.id)
    return v


async def restore(db: AsyncSession, skill: Skill, version: int, *, by: str) -> SkillVersion:
    old = (await db.execute(select(SkillVersion).where(SkillVersion.skill_id == skill.id, SkillVersion.version == version))).scalars().first()
    if old is None:
        raise SkillError("That version doesn't exist.")
    v = await save_version(db, skill, instructions=old.instructions, test_inputs=old.test_inputs, by=by, note=f"Restored version {version}")
    return v or await current(db, skill)


async def valid_ids(db: AsyncSession, ids: list[int]) -> list[int]:
    wanted = sorted({int(i) for i in ids})
    if not wanted:
        return []
    found = {s.id for s in (await db.execute(select(Skill).where(Skill.id.in_(wanted), Skill.archived.is_(False)))).scalars()}
    missing = [i for i in wanted if i not in found]
    if missing:
        raise SkillError(f"Unknown or archived skills: {', '.join(map(str, missing))}.")
    return wanted


async def context_for(db: AsyncSession, agent: Agent) -> str:
    """The attached skills' current instructions, for the agent's system context."""
    ids = [int(i) for i in (agent.skills or []) if str(i).isdigit()]
    rows = (await db.execute(select(Skill, SkillVersion).join(SkillVersion, (SkillVersion.skill_id == Skill.id) &
                                                               (SkillVersion.version == Skill.current_version))
                             .where(Skill.archived.is_(False), Skill.id.in_(ids) | Skill.company_wide.is_(True))
                             .order_by(Skill.company_wide.desc(), Skill.name))).all()  # fmt: skip
    if not rows:
        return ""
    parts, used = [], 0
    for skill, version in rows:
        label = "Company style guide" if skill.company_wide else "Skill"
        block = f"## {label}: {skill.name}\n{version.instructions.strip()}"
        if used + len(block) > CONTEXT_MAX_CHARS:
            parts.append(f"(More skills attached but left out for length: {skill.name} …)")
            break
        parts.append(block)
        used += len(block)
    return "Skills you have (follow them whenever they apply):\n\n" + "\n\n".join(parts)


async def run_tests(db: AsyncSession, skill: Skill, version: SkillVersion, *, agent: Agent | None, names: list[str] | None = None) -> list[dict[str, Any]]:
    """Run saved test inputs through the model with this version's instructions (no tools). Saves the results."""
    from app.llm import gateway
    from app.runtime.context import stable_prompt

    inputs = [t for t in version.test_inputs or [] if not names or t["name"] in names][:TESTS_PER_RUN]
    if not inputs:
        raise SkillError("Add a test input first.")
    company = await tenancy.current_row(db)
    base = stable_prompt(agent, company) if agent is not None else "You are an agent at Lets Automation."
    system = f"{base}\n\nSkills you have (follow them whenever they apply):\n\n## Skill: {skill.name}\n{version.instructions}"
    model = agent.model if agent is not None else get_settings().model_worker
    results = []
    for t in inputs:
        try:
            text, _usage = await gateway.complete(model=model, system=system, prompt=t["input"], max_tokens=4000, effort="medium",
                                                  meta=gateway.CallMeta(agent_id=agent.id if agent else None, purpose="skill_test"))  # fmt: skip
            results.append({"name": t["name"], "output": text, "error": None, "at": utcnow().isoformat(), "agent": agent.name if agent else None})
        except gateway.LLMError as exc:
            results.append({"name": t["name"], "output": "", "error": str(exc), "at": utcnow().isoformat(), "agent": agent.name if agent else None})
    keep = {r["name"]: r for r in version.last_results or []}
    keep.update({r["name"]: r for r in results})
    version.last_results = list(keep.values())
    return results


async def skill_out(db: AsyncSession, skill: Skill, *, full: bool = False) -> dict[str, Any]:
    agents = [a for a in (await db.execute(select(Agent))).scalars() if skill.id in [int(i) for i in (a.skills or []) if str(i).isdigit()]]
    out: dict[str, Any] = {"id": skill.id, "name": skill.name, "description": skill.description, "version": skill.current_version,
                           "archived": skill.archived, "company_wide": skill.company_wide, "agents": [{"id": a.id, "name": a.name} for a in agents],
                           "updated_at": skill.updated_at.isoformat() if skill.updated_at else None}  # fmt: skip
    if full:
        cur = await current(db, skill)
        versions = (await db.execute(select(SkillVersion).where(SkillVersion.skill_id == skill.id).order_by(SkillVersion.version.desc()))).scalars()
        out |= {"instructions": cur.instructions, "test_inputs": cur.test_inputs or [], "last_results": cur.last_results or [],
                "versions": [{"version": v.version, "note": v.note, "changed_by": v.changed_by,
                              "created_at": v.created_at.isoformat() if v.created_at else None} for v in versions]}  # fmt: skip
    return out
