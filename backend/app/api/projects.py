"""Chat projects: private folders of chats with a name, emoji, colour, instructions and a default agent."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.session import get_db
from app.models import Agent, AgentStatus, ChatProject, Conversation, Message, User

router = APIRouter(prefix="/api/projects", tags=["chat"])

MAX_PROJECTS = 50
COLORS = ("", "blue", "green", "amber", "red", "violet")


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    emoji: str = Field(default="📁", max_length=16)
    color: str = ""
    instructions: str = Field(default="", max_length=8000)
    default_agent_id: int | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    emoji: str | None = Field(default=None, max_length=16)
    color: str | None = None
    instructions: str | None = Field(default=None, max_length=8000)
    default_agent_id: int | None = None
    position: int | None = None


def project_out(p: ChatProject, chats: int = 0, agent: Agent | None = None) -> dict[str, Any]:
    return {"id": p.id, "name": p.name, "emoji": p.emoji or "📁", "color": p.color, "instructions": p.instructions,
            "default_agent_id": p.default_agent_id, "default_agent_name": agent.name if agent else None,
            "position": p.position, "chats": chats, "created_at": p.created_at.isoformat() if p.created_at else None}  # fmt: skip


async def own_project(db: AsyncSession, user: User, project_id: int) -> ChatProject:
    p = await db.get(ChatProject, project_id)
    if p is None or p.user_id != user.id:
        raise HTTPException(404, "Project not found.")
    return p


async def _check(db: AsyncSession, color: str | None, agent_id: int | None) -> None:
    if color is not None and color not in COLORS:
        raise HTTPException(422, f"Colour must be one of: {', '.join(c or 'none' for c in COLORS)}.")
    if agent_id is not None:
        a = await db.get(Agent, agent_id)
        if a is None or a.status == AgentStatus.terminated:
            raise HTTPException(422, "That agent doesn't exist any more. Pick another default agent.")


async def _counts(db: AsyncSession, user: User) -> dict[int, int]:
    rows = await db.execute(select(Conversation.project_id, func.count()).where(
        Conversation.user_id == user.id, Conversation.project_id.is_not(None), Conversation.archived.is_(False)).group_by(Conversation.project_id))  # fmt: skip
    return dict(rows.all())


@router.get("")
async def list_projects(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    projects = (await db.execute(select(ChatProject).where(ChatProject.user_id == user.id).order_by(ChatProject.position, ChatProject.id))).scalars().all()
    counts = await _counts(db, user)
    agents = {a.id: a for a in (await db.execute(select(Agent))).scalars()}
    return [project_out(p, counts.get(p.id, 0), agents.get(p.default_agent_id or 0)) for p in projects]


@router.post("", status_code=201)
async def create_project(body: ProjectIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    n = (await db.execute(select(func.count()).select_from(ChatProject).where(ChatProject.user_id == user.id))).scalar_one()
    if n >= MAX_PROJECTS:
        raise HTTPException(422, f"You already have {MAX_PROJECTS} projects. Delete or merge one first.")
    await _check(db, body.color, body.default_agent_id)
    p = ChatProject(user_id=user.id, name=body.name.strip(), emoji=body.emoji.strip() or "📁", color=body.color,
                    instructions=body.instructions.strip(), default_agent_id=body.default_agent_id, position=n)  # fmt: skip
    db.add(p)
    await db.commit()
    await db.refresh(p)
    return project_out(p, 0, await db.get(Agent, p.default_agent_id) if p.default_agent_id else None)


@router.get("/{project_id}")
async def get_project(project_id: int, archived: bool = Query(default=False), user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:  # fmt: skip
    from app.api.chats import conv_out  # local: chats imports this module

    p = await own_project(db, user, project_id)
    rows = (await db.execute(select(Conversation, Agent).join(Agent, Agent.id == Conversation.agent_id)
                             .where(Conversation.project_id == p.id, Conversation.archived.is_(archived))
                             .order_by(Conversation.pinned.desc(), Conversation.updated_at.desc()))).all()  # fmt: skip
    counts = await _counts(db, user)
    agent = await db.get(Agent, p.default_agent_id) if p.default_agent_id else None
    return project_out(p, counts.get(p.id, 0), agent) | {"conversations": [conv_out(c, a).model_dump() for c, a in rows]}


@router.patch("/{project_id}")
async def update_project(project_id: int, body: ProjectPatch, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    p = await own_project(db, user, project_id)
    changes = body.model_dump(exclude_unset=True)
    await _check(db, changes.get("color"), changes.get("default_agent_id"))
    for k, v in changes.items():
        if k in ("name", "instructions") and isinstance(v, str):
            v = v.strip()
        if k == "emoji":
            v = (v or "").strip() or "📁"
        if k == "name" and not v:
            raise HTTPException(422, "A project needs a name.")
        setattr(p, k, v)
    await db.commit()
    counts = await _counts(db, user)
    return project_out(p, counts.get(p.id, 0), await db.get(Agent, p.default_agent_id) if p.default_agent_id else None)


@router.delete("/{project_id}", status_code=204)
async def delete_project(project_id: int, delete_chats: bool = Query(default=False), user: User = Depends(current_user),
                         db: AsyncSession = Depends(get_db)) -> None:  # fmt: skip
    """Delete a project. Its chats move back to Recent, unless `delete_chats=true` removes them too."""
    p = await own_project(db, user, project_id)
    if delete_chats:
        ids = list((await db.execute(select(Conversation.id).where(Conversation.project_id == p.id))).scalars())
        if ids:
            await db.execute(delete(Message).where(Message.conversation_id.in_(ids)))
            await db.execute(delete(Conversation).where(Conversation.id.in_(ids)))
    else:
        await db.execute(update(Conversation).where(Conversation.project_id == p.id).values(project_id=None))
    await db.delete(p)
    await db.commit()
