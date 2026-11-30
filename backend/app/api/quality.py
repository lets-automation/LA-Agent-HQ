"""Feedback on answers (👍/👎) and quality checks (saved test tasks per agent)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Agent, Conversation, EvalCase, EvalRun, Feedback, Message, User
from app.runtime.queue import spawn
from app.services import quality as svc

router = APIRouter(prefix="/api", tags=["quality"])
MAX_PARALLEL_CHECKS = 10


async def _own_message(db: AsyncSession, user: User, message_id: int) -> tuple[Message, Conversation]:
    m = await db.get(Message, message_id)
    conv = await db.get(Conversation, m.conversation_id) if m else None
    if m is None or conv is None or conv.user_id != user.id or m.role != "assistant":
        raise HTTPException(404, "Answer not found.")
    return m, conv


class FeedbackIn(BaseModel):
    rating: Literal[1, -1]
    comment: str = Field(default="", max_length=2000)


@router.put("/messages/{message_id}/feedback")
async def give_feedback(message_id: int, body: FeedbackIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Rate an answer. A 👎, or a 👍 with a comment, is turned into a lesson in the agent's memory (in the background)."""
    m, conv = await _own_message(db, user, message_id)
    fb = (await db.execute(select(Feedback).where(Feedback.message_id == m.id, Feedback.user_id == user.id))).scalars().first()
    changed = fb is None or fb.rating != body.rating or fb.comment != body.comment.strip()
    if fb is None:
        fb = Feedback(message_id=m.id, user_id=user.id, agent_id=conv.agent_id, rating=body.rating)
        db.add(fb)
    fb.rating, fb.comment = body.rating, body.comment.strip()
    await db.commit()
    if changed and (body.rating < 0 or fb.comment):
        spawn(svc.record_feedback_lesson(fb.id))
    return {"rating": fb.rating, "comment": fb.comment, "learning": changed and (body.rating < 0 or bool(fb.comment))}


@router.delete("/messages/{message_id}/feedback", status_code=204)
async def remove_feedback(message_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> None:
    m, _ = await _own_message(db, user, message_id)
    for fb in (await db.execute(select(Feedback).where(Feedback.message_id == m.id, Feedback.user_id == user.id))).scalars():
        await db.delete(fb)
    await db.commit()


@router.post("/messages/{message_id}/save-check", status_code=201)
async def save_check(message_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Turn a good answer into a quality check for that agent."""
    m, _ = await _own_message(db, user, message_id)
    try:
        case = await svc.save_as_check(m, created_by=f"user:{user.id}")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"id": case.id, "agent_id": case.agent_id, "name": case.name}


# --- quality checks ---------------------------------------------------------------------------------------------------


class CaseIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    prompt: str = Field(min_length=5, max_length=8000)
    criteria: str = Field(min_length=5, max_length=4000)


class CasePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    prompt: str | None = Field(default=None, min_length=5, max_length=8000)
    criteria: str | None = Field(default=None, min_length=5, max_length=4000)


@router.get("/agents/{agent_id}/checks")
async def list_checks(agent_id: int, _: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    if await db.get(Agent, agent_id) is None:
        raise HTTPException(404, "Agent not found.")
    return await svc.cases_out(agent_id)


@router.post("/agents/{agent_id}/checks", status_code=201)
async def create_check(agent_id: int, body: CaseIn, user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    if await db.get(Agent, agent_id) is None:
        raise HTTPException(404, "Agent not found.")
    case = EvalCase(agent_id=agent_id, name=body.name.strip(), prompt=body.prompt.strip(), criteria=body.criteria.strip(), created_by=f"user:{user.id}")
    db.add(case)
    await db.commit()
    return {"id": case.id}


@router.patch("/checks/{case_id}")
async def update_check(case_id: int, body: CasePatch, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    case = await db.get(EvalCase, case_id)
    if case is None:
        raise HTTPException(404, "Check not found.")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(case, k, v.strip())
    await db.commit()
    return {"id": case.id}


@router.delete("/checks/{case_id}", status_code=204)
async def delete_check(case_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    case = await db.get(EvalCase, case_id)
    if case is not None:
        await db.delete(case)
        await db.commit()


@router.post("/checks/{case_id}/run", status_code=202)
async def run_check(case_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Run one check now (in the background; uses the AI engine). Poll the agent's checks for the result."""
    if await db.get(EvalCase, case_id) is None:
        raise HTTPException(404, "Check not found.")
    if (await db.execute(select(EvalRun.id).where(EvalRun.case_id == case_id, EvalRun.status == "running"))).first():
        raise HTTPException(409, "This check is already running.")
    run_id = await svc.start_run(case_id)
    spawn(svc.execute_run(run_id))
    return {"run_id": run_id}


@router.post("/agents/{agent_id}/checks/run", status_code=202)
async def run_all(agent_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Run every check for this agent, one after another, in the background."""
    cases = [c.id for c in (await db.execute(select(EvalCase).where(EvalCase.agent_id == agent_id).order_by(EvalCase.id))).scalars()]
    if not cases:
        raise HTTPException(400, "Add a check first.")
    cases = cases[:MAX_PARALLEL_CHECKS]
    run_ids = [await svc.start_run(c) for c in cases]

    async def sequential() -> None:
        for rid in run_ids:
            await svc.execute_run(rid)

    spawn(sequential())
    return {"run_ids": run_ids}
