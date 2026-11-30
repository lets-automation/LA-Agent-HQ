"""Missions API: live progress for the chat card and the Missions list."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Mission, User
from app.runtime import events
from app.runtime.queue import commit_and_wake
from app.services import missions as svc

router = APIRouter(prefix="/api/missions", tags=["missions"])


@router.get("")
async def list_missions(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    rows = (await db.execute(select(Mission).order_by(Mission.id.desc()).limit(50))).scalars()
    return [await svc.mission_out(db, m) for m in rows]


@router.get("/{mission_id}")
async def get_mission(mission_id: int, _: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    m = await db.get(Mission, mission_id)
    if m is None:
        raise HTTPException(404, "Mission not found.")
    return await svc.mission_out(db, m)


@router.post("/{mission_id}/cancel")
async def cancel(mission_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    m = await db.get(Mission, mission_id)
    if m is None:
        raise HTTPException(404, "Mission not found.")
    if m.status not in ("running", "synthesizing"):
        raise HTTPException(409, f"This mission is already {m.status}.")
    await svc.cancel(db, m)
    await commit_and_wake(db)
    await events.publish({"type": "mission_cancelled", "mission_id": m.id})
    return await svc.mission_out(db, m)
