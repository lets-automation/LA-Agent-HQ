"""Chats: list/create/rename/delete conversations, send messages (SSE stream), regenerate."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Agent, AgentStatus, Conversation, Feedback, Message, UploadedFile, User
from app.runtime.chat import message_out, start_turn
from app.services import ratelimit
from app.services.seed import get_chief

router = APIRouter(prefix="/api/conversations", tags=["chat"])

KEEPALIVE_S = 15
CHAT_PER_MIN = 20


class ConversationOut(BaseModel):
    id: int
    title: str
    agent_id: int
    agent_name: str
    agent_avatar: str
    updated_at: str


class CreateIn(BaseModel):
    agent_id: int | None = None


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class SendIn(BaseModel):
    content: str = Field(default="", max_length=100_000)
    file_ids: list[int] = Field(default_factory=list, max_length=10)


def _conv_out(c: Conversation, a: Agent) -> ConversationOut:
    return ConversationOut(id=c.id, title=c.title, agent_id=a.id, agent_name=a.name, agent_avatar=a.avatar,
                           updated_at=c.updated_at.isoformat())  # fmt: skip


async def _own(db: AsyncSession, user: User, conversation_id: int) -> Conversation:
    conv = await db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.id:
        raise HTTPException(404, "Chat not found.")
    return conv


@router.get("", response_model=list[ConversationOut])
async def list_conversations(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[ConversationOut]:
    rows = await db.execute(
        select(Conversation, Agent).join(Agent, Agent.id == Conversation.agent_id)
        .where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc()).limit(200)
    )  # fmt: skip
    return [_conv_out(c, a) for c, a in rows.all()]


@router.post("", response_model=ConversationOut, status_code=201)
async def create_conversation(body: CreateIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> ConversationOut:
    agent = await db.get(Agent, body.agent_id) if body.agent_id else await get_chief(db)
    if agent is None or agent.status == AgentStatus.terminated:
        raise HTTPException(404, "That agent doesn't exist.")
    conv = Conversation(user_id=user.id, agent_id=agent.id)
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return _conv_out(conv, agent)


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    conv = await _own(db, user, conversation_id)
    agent = await db.get(Agent, conv.agent_id)
    assert agent is not None
    msgs = list((await db.execute(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id))).scalars())
    ratings = dict((await db.execute(select(Feedback.message_id, Feedback.rating).where(
        Feedback.user_id == user.id, Feedback.message_id.in_([m.id for m in msgs])))).all()) if msgs else {}  # fmt: skip
    return {"conversation": _conv_out(conv, agent).model_dump(),
            "messages": [message_out(m) | {"feedback": ratings.get(m.id)} for m in msgs]}  # fmt: skip


@router.patch("/{conversation_id}", response_model=ConversationOut)
async def rename_conversation(conversation_id: int, body: RenameIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> ConversationOut:
    conv = await _own(db, user, conversation_id)
    conv.title = body.title.strip()
    await db.commit()
    agent = await db.get(Agent, conv.agent_id)
    assert agent is not None
    return _conv_out(conv, agent)


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> None:
    conv = await _own(db, user, conversation_id)
    await db.execute(delete(Message).where(Message.conversation_id == conv.id))
    await db.delete(conv)
    await db.commit()


def _sse(queue: asyncio.Queue[dict[str, Any] | None], first: list[dict[str, Any]]) -> StreamingResponse:
    async def gen() -> AsyncIterator[str]:
        for event in first:
            yield f"data: {json.dumps(event)}\n\n"
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if event is None:
                break
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})  # fmt: skip


async def _busy(db: AsyncSession, conversation_id: int) -> bool:
    row = await db.execute(select(Message.id).where(Message.conversation_id == conversation_id, Message.status == "streaming"))
    return row.first() is not None


@router.post("/{conversation_id}/messages")
async def send_message(conversation_id: int, body: SendIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> StreamingResponse:
    conv = await _own(db, user, conversation_id)
    await ratelimit.enforce(f"chat:{user.id}", CHAT_PER_MIN, 60, "You're sending messages very fast. Wait a moment and try again.")
    if not body.content.strip() and not body.file_ids:
        raise HTTPException(400, "Type a message or attach a file.")
    if await _busy(db, conv.id):
        raise HTTPException(409, "Still answering the previous message. Wait for it to finish.")
    attachments: list[dict[str, Any]] = []
    if body.file_ids:
        files = (await db.execute(select(UploadedFile).where(UploadedFile.id.in_(body.file_ids), UploadedFile.user_id == user.id))).scalars().all()
        if len(files) != len(set(body.file_ids)):
            raise HTTPException(404, "One of the attached files wasn't found. Upload it again.")
        attachments = [{"id": f.id, "filename": f.filename, "mime": f.mime, "size": f.size} for f in files]
    user_msg = Message(conversation_id=conv.id, role="user", content=body.content.strip(), attachments=attachments)
    assistant = Message(conversation_id=conv.id, role="assistant", content="", status="streaming")
    db.add_all([user_msg, assistant])
    conv.updated_at = utcnow()
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(assistant)
    queue = start_turn(conv.id, user_msg.id, assistant.id)
    return _sse(queue, [{"type": "start", "user_message": message_out(user_msg), "assistant_message": message_out(assistant)}])


@router.post("/{conversation_id}/regenerate")
async def regenerate(conversation_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> StreamingResponse:
    """Replace the last assistant answer with a fresh one."""
    conv = await _own(db, user, conversation_id)
    await ratelimit.enforce(f"chat:{user.id}", CHAT_PER_MIN, 60, "You're sending messages very fast. Wait a moment and try again.")
    if await _busy(db, conv.id):
        raise HTTPException(409, "Still answering. Wait for it to finish.")
    last = (await db.execute(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc()))).scalars().first()
    if last is None:
        raise HTTPException(400, "Nothing to regenerate yet.")
    if last.role == "assistant":
        await db.delete(last)
    last_user = (await db.execute(select(Message).where(Message.conversation_id == conv.id, Message.role == "user").order_by(Message.id.desc()))).scalars().first()
    if last_user is None:
        raise HTTPException(400, "Nothing to regenerate yet.")
    assistant = Message(conversation_id=conv.id, role="assistant", content="", status="streaming")
    db.add(assistant)
    await db.commit()
    await db.refresh(assistant)
    queue = start_turn(conv.id, last_user.id, assistant.id)
    return _sse(queue, [{"type": "start", "assistant_message": message_out(assistant)}])
