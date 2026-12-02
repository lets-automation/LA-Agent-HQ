"""Skills library API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Agent, Skill, SkillVersion, User
from app.runtime.queue import commit_and_wake
from app.services import revisions
from app.services import skills as svc

router = APIRouter(prefix="/api/skills", tags=["skills"])


class TestInput(BaseModel):
    name: str = Field(default="", max_length=80)
    input: str = Field(default="", max_length=4000)


class SkillIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    instructions: str = Field(min_length=10, max_length=20_000)
    test_inputs: list[TestInput] = Field(default_factory=list)


class SkillPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    instructions: str | None = Field(default=None, min_length=10, max_length=20_000)
    test_inputs: list[TestInput] | None = None
    note: str = Field(default="", max_length=300)
    archived: bool | None = None
    company_wide: bool | None = None


class AgentsIn(BaseModel):
    agent_ids: list[int]


class TestIn(BaseModel):
    agent_id: int | None = None
    names: list[str] | None = None
    version: int | None = None


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


async def _get(db: AsyncSession, skill_id: int) -> Skill:
    s = await db.get(Skill, skill_id)
    if s is None:
        raise HTTPException(404, "Skill not found.")
    return s


@router.get("")
async def list_skills(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return [await svc.skill_out(db, s) for s in (await db.execute(select(Skill).order_by(Skill.archived, Skill.name))).scalars()]


@router.get("/{skill_id}")
async def get_skill(skill_id: int, _: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await svc.skill_out(db, await _get(db, skill_id), full=True)


@router.get("/{skill_id}/versions/{version}")
async def get_version(skill_id: int, version: int, _: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    v = (await db.execute(select(SkillVersion).where(SkillVersion.skill_id == skill_id, SkillVersion.version == version))).scalars().first()
    if v is None:
        raise HTTPException(404, "Version not found.")
    return {"version": v.version, "instructions": v.instructions, "test_inputs": v.test_inputs, "note": v.note}


@router.post("", status_code=201)
async def create(body: SkillIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        skill = await svc.create(db, name=body.name, description=body.description, instructions=body.instructions,
                                 test_inputs=[t.model_dump() for t in body.test_inputs], by=f"user:{admin.id}")  # fmt: skip
    except svc.SkillError as exc:
        raise _bad(exc) from exc
    await db.commit()
    return await svc.skill_out(db, skill, full=True)


@router.patch("/{skill_id}")
async def update(skill_id: int, body: SkillPatch, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    skill = await _get(db, skill_id)
    try:
        if body.name is not None and " ".join(body.name.split()) != skill.name:
            name = " ".join(body.name.split())
            if (await db.execute(select(Skill.id).where(Skill.name == name))).first():
                raise svc.SkillError(f"There is already a skill called {name}.")
            skill.name = name
        if body.description is not None:
            skill.description = body.description.strip()
        if body.archived is not None:
            skill.archived = body.archived
        if body.company_wide is not None:
            skill.company_wide = body.company_wide
        if body.instructions is not None or body.test_inputs is not None:
            cur = await svc.current(db, skill)
            await svc.save_version(db, skill, by=f"user:{admin.id}", note=body.note,
                                   instructions=body.instructions if body.instructions is not None else cur.instructions,
                                   test_inputs=[t.model_dump() for t in body.test_inputs] if body.test_inputs is not None else cur.test_inputs)  # fmt: skip
    except svc.SkillError as exc:
        raise _bad(exc) from exc
    await commit_and_wake(db)
    return await svc.skill_out(db, skill, full=True)


@router.post("/{skill_id}/versions/{version}/restore")
async def restore(skill_id: int, version: int, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    skill = await _get(db, skill_id)
    try:
        await svc.restore(db, skill, version, by=f"user:{admin.id}")
    except svc.SkillError as exc:
        raise _bad(exc) from exc
    await commit_and_wake(db)
    return await svc.skill_out(db, skill, full=True)


@router.put("/{skill_id}/agents")
async def set_agents(skill_id: int, body: AgentsIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Which agents have this skill (each change is saved in the agent's history)."""
    skill = await _get(db, skill_id)
    wanted = set(body.agent_ids)
    for agent in (await db.execute(select(Agent))).scalars():
        has = [int(i) for i in (agent.skills or []) if str(i).isdigit()]
        should = agent.id in wanted
        if should == (skill.id in has):
            continue
        before = revisions.snapshot(agent)
        agent.skills = sorted(set(has) | {skill.id}) if should else [i for i in has if i != skill.id]
        await revisions.record(db, agent, before, changed_by=f"user:{admin.id}",
                               reason=f"{'Added' if should else 'Removed'} skill {skill.name}")  # fmt: skip
    await commit_and_wake(db)
    return await svc.skill_out(db, skill, full=True)


@router.post("/{skill_id}/test")
async def test(skill_id: int, body: TestIn, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Run saved test inputs (up to 5) with this skill, as a chosen agent would see it. Uses the AI engine."""
    skill = await _get(db, skill_id)
    agent = await db.get(Agent, body.agent_id) if body.agent_id else None
    if body.agent_id and agent is None:
        raise HTTPException(400, "That agent doesn't exist.")
    version = (await db.execute(select(SkillVersion).where(SkillVersion.skill_id == skill.id,
                                                           SkillVersion.version == (body.version or skill.current_version)))).scalars().first()  # fmt: skip
    if version is None:
        raise HTTPException(404, "Version not found.")
    try:
        results = await svc.run_tests(db, skill, version, agent=agent, names=body.names)
    except svc.SkillError as exc:
        raise _bad(exc) from exc
    await db.commit()
    return {"version": version.version, "results": results}
