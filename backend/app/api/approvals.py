"""Approvals queue summary (sidebar badge): pending hire proposals + pending external actions."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.session import get_db
from app.models import HireRequest, HireStatus, User

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("/summary")
async def summary(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, int]:
    hires = (await db.execute(select(func.count()).select_from(HireRequest).where(HireRequest.status == HireStatus.pending))).scalar_one()
    return {"hires": int(hires), "actions": 0, "total": int(hires)}
