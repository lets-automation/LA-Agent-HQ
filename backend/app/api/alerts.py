"""Board alerts (sidebar bell)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Alert, User
from app.services.alerts import alert_out

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.get("")
async def list_alerts(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    rows = (await db.execute(select(Alert).where(Alert.dismissed_at.is_(None)).order_by(Alert.id.desc()).limit(50))).scalars()
    unread = (await db.execute(select(func.count()).select_from(Alert).where(Alert.read_at.is_(None), Alert.dismissed_at.is_(None)))).scalar_one()
    return {"alerts": [alert_out(a) for a in rows], "unread": unread}


class ReadIn(BaseModel):
    ids: list[int] | None = None  # None = all


@router.post("/read")
async def mark_read(body: ReadIn, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    q = update(Alert).where(Alert.read_at.is_(None))
    if body.ids is not None:
        q = q.where(Alert.id.in_(body.ids))
    await db.execute(q.values(read_at=utcnow()))
    await db.commit()
    return {"ok": True}


@router.post("/dismiss")
async def dismiss(body: ReadIn, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Remove alerts from the bell (`ids`, or all when None). They stay in the database, so the same alert
    (same dedupe key) does not fire again; a new situation (next month's budget, a new plan window) still alerts."""
    now = utcnow()
    q = update(Alert).where(Alert.dismissed_at.is_(None))
    if body.ids is not None:
        q = q.where(Alert.id.in_(body.ids))
    result = await db.execute(q.values(dismissed_at=now, read_at=func.coalesce(Alert.read_at, now)))
    await db.commit()
    return {"ok": True, "removed": result.rowcount}
