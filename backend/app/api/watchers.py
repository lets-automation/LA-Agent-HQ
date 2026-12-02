"""Watchers API (pages / feeds to monitor)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Agent, User, Watcher
from app.runtime.queue import commit_and_wake
from app.services import alerts
from app.services import watchers as svc

router = APIRouter(prefix="/api/watchers", tags=["watchers"])


class WatcherIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    url: str = Field(min_length=10, max_length=1000)
    every_minutes: int = Field(default=60, ge=svc.MIN_EVERY_MINUTES, le=60 * 24 * 7)
    condition: Literal["change", "contains", "missing"] = "change"
    keyword: str = Field(default="", max_length=200)
    action: Literal["alert", "task"] = "alert"
    agent_id: int | None = None
    instruction: str = Field(default="", max_length=4000)
    enabled: bool = True


class WatcherPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    url: str | None = Field(default=None, min_length=10, max_length=1000)
    every_minutes: int | None = Field(default=None, ge=svc.MIN_EVERY_MINUTES, le=60 * 24 * 7)
    condition: Literal["change", "contains", "missing"] | None = None
    keyword: str | None = Field(default=None, max_length=200)
    action: Literal["alert", "task"] | None = None
    agent_id: int | None = None
    instruction: str | None = Field(default=None, max_length=4000)
    enabled: bool | None = None


async def _out(db: AsyncSession, w: Watcher) -> dict[str, Any]:
    agent = await db.get(Agent, w.agent_id) if w.agent_id else None
    return svc.watcher_out(w, agent.name if agent else None)


def _validate(url: str, condition: str, keyword: str, action: str, agent_id: int | None) -> None:
    if not url.startswith(("https://", "http://")):
        raise HTTPException(400, "The address must start with https://")
    if condition != "change" and not keyword.strip():
        raise HTTPException(400, "Give the word or phrase to look for.")
    if action == "task" and not agent_id:
        raise HTTPException(400, "Pick the agent who gets the task.")


@router.get("")
async def list_watchers(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return [await _out(db, w) for w in (await db.execute(select(Watcher).order_by(Watcher.id))).scalars()]


@router.post("", status_code=201)
async def create(body: WatcherIn, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    _validate(body.url, body.condition, body.keyword, body.action, body.agent_id)
    w = Watcher(**body.model_dump())
    db.add(w)
    await db.commit()
    return await _out(db, w)


@router.patch("/{watcher_id}")
async def update(watcher_id: int, body: WatcherPatch, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    w = await db.get(Watcher, watcher_id)
    if w is None:
        raise HTTPException(404, "Watcher not found.")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(w, k, v)
    _validate(w.url, w.condition, w.keyword, w.action, w.agent_id)
    if "url" in changes or "condition" in changes or "keyword" in changes:
        w.last_hash, w.last_text = None, ""  # start a fresh baseline
    await db.commit()
    return await _out(db, w)


@router.delete("/{watcher_id}", status_code=204)
async def delete(watcher_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    w = await db.get(Watcher, watcher_id)
    if w is not None:
        await db.delete(w)
        await db.commit()


@router.post("/{watcher_id}/check")
async def check_now(watcher_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    w = await db.get(Watcher, watcher_id)
    if w is None:
        raise HTTPException(404, "Watcher not found.")
    result = await svc.check(db, w)
    fired = db.info.pop("watcher_alerts", [])
    out = await _out(db, w)
    await commit_and_wake(db)
    for wid, name, url, what in fired:
        stamp = w.last_changed_at.isoformat() if w.last_changed_at else ""
        await alerts.fire(f"watcher:{wid}:{stamp}", kind="watcher", level="info", title=f"{name} changed", body=what[:600], link=url)
    return {"result": result, "watcher": out}
