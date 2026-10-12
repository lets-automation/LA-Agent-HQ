"""Hire proposals: list/view, and the Board's approve (optionally with edits) / reject."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Agent, HireRequest, HireStatus, User
from app.runtime.queue import commit_and_wake
from app.services import hiring
from app.services.agents import AgentRuleError

router = APIRouter(prefix="/api/hires", tags=["hiring"])


class ApproveIn(BaseModel):
    edits: dict[str, Any] | None = None  # any AgentSpec fields to change before hiring
    comment: str = Field(default="", max_length=2000)


class RejectIn(BaseModel):
    comment: str = Field(default="", max_length=2000)


async def hire_out(db: AsyncSession, h: HireRequest) -> dict[str, Any]:
    names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    spec = dict(h.spec_json)
    return {
        "id": h.id, "status": h.status.value, "reason": h.reason, "comment": h.comment, "spec": spec,
        "manager_name": names.get(spec.get("manager_id")) if spec.get("manager_id") else "Board",
        "proposed_by": names.get(h.proposed_by_agent_id, "Board") if h.proposed_by_agent_id else "Board",
        "agent_id": h.agent_id, "conversation_id": h.conversation_id,
        "created_at": h.created_at.isoformat() if h.created_at else None,
        "decided_at": h.decided_at.isoformat() if h.decided_at else None,
    }  # fmt: skip


async def _get(db: AsyncSession, hire_id: int) -> HireRequest:
    h = await db.get(HireRequest, hire_id)
    if h is None:
        raise HTTPException(404, "Hire request not found.")
    return h


@router.get("")
async def list_hires(status: HireStatus | None = None, _user: User = Depends(current_user),
                     db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:  # fmt: skip
    q = select(HireRequest).order_by(HireRequest.id.desc()).limit(100)
    if status is not None:
        q = q.where(HireRequest.status == status)
    return [await hire_out(db, h) for h in (await db.execute(q)).scalars()]


@router.get("/{hire_id}")
async def get_hire(hire_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await hire_out(db, await _get(db, hire_id))


@router.post("/{hire_id}/approve")
async def approve(hire_id: int, body: ApproveIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    h = await _get(db, hire_id)
    try:
        await hiring.approve(db, h, user_id=admin.id, edits=body.edits, comment=body.comment)
    except (AgentRuleError, ValueError) as exc:
        await db.rollback()
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    return await hire_out(db, h)


@router.post("/{hire_id}/reject")
async def reject(hire_id: int, body: RejectIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    h = await _get(db, hire_id)
    try:
        await hiring.reject(db, h, user_id=admin.id, comment=body.comment)
    except AgentRuleError as exc:
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    return await hire_out(db, h)
