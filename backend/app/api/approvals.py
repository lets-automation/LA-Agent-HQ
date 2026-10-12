"""Approvals queue: external actions (and the badge count, which also covers hire proposals)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Agent, Approval, ApprovalStatus, HireRequest, HireStatus, User
from app.runtime import events
from app.runtime.queue import commit_and_wake
from app.services import approvals as svc

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class DecideIn(BaseModel):
    edits: dict[str, Any] | None = None  # changed tool input fields (e.g. the message text)
    comment: str = Field(default="", max_length=2000)


async def approval_out(db: AsyncSession, a: Approval) -> dict[str, Any]:
    agent = await db.get(Agent, a.agent_id) if a.agent_id else None
    return {
        "id": a.id, "action_type": a.action_type, "status": a.status.value, "preview": a.preview, "payload": a.payload_json,
        "agent_id": a.agent_id, "agent_name": agent.name if agent else None, "agent_avatar": agent.avatar if agent else None,
        "task_id": a.task_id, "conversation_id": a.conversation_id, "comment": a.comment, "result": a.result,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
    }  # fmt: skip


@router.get("/summary")
async def summary(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, int]:
    hires = (await db.execute(select(func.count()).select_from(HireRequest).where(HireRequest.status == HireStatus.pending))).scalar_one()
    actions = (await db.execute(select(func.count()).select_from(Approval).where(Approval.status == ApprovalStatus.pending))).scalar_one()
    return {"hires": int(hires), "actions": int(actions), "total": int(hires) + int(actions)}


@router.get("")
async def list_approvals(status: ApprovalStatus | None = None, _user: User = Depends(current_user),
                         db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:  # fmt: skip
    q = select(Approval).order_by(Approval.id.desc()).limit(100)
    if status is not None:
        q = q.where(Approval.status == status)
    return [await approval_out(db, a) for a in (await db.execute(q)).scalars()]


async def _get(db: AsyncSession, approval_id: int) -> Approval:
    a = await db.get(Approval, approval_id)
    if a is None:
        raise HTTPException(404, "Approval not found.")
    return a


@router.get("/{approval_id}")
async def get_approval(approval_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await approval_out(db, await _get(db, approval_id))


@router.post("/{approval_id}/approve")
async def approve(approval_id: int, body: DecideIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    a = await _get(db, approval_id)
    try:
        await svc.approve(db, a, user_id=admin.id, edits=body.edits, comment=body.comment)
    except svc.ApprovalError as exc:
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    await events.publish({"type": "approval_decided", "approval_id": a.id, "status": a.status.value, "agent_id": a.agent_id})
    return await approval_out(db, a)


@router.post("/{approval_id}/reject")
async def reject(approval_id: int, body: DecideIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    a = await _get(db, approval_id)
    try:
        await svc.reject(db, a, user_id=admin.id, comment=body.comment)
    except svc.ApprovalError as exc:
        raise HTTPException(400, str(exc)) from exc
    await commit_and_wake(db)
    await events.publish({"type": "approval_decided", "approval_id": a.id, "status": a.status.value, "agent_id": a.agent_id})
    return await approval_out(db, a)
