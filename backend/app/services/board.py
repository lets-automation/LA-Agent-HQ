"""Agents talking to the Board outside a live chat: reports and questions land as chat messages."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import Agent, Conversation, Message, Role, User
from app.runtime import events


async def board_conversations(db: AsyncSession, agent: Agent, conversation_id: int | None) -> list[Conversation]:
    """Where an agent's report goes: the chat the work came from, else an 'Updates from <agent>' chat per admin."""
    if conversation_id is not None:
        conv = await db.get(Conversation, conversation_id)
        if conv is not None:
            return [conv]
    admins = (await db.execute(select(User).where(User.role == Role.admin, User.active.is_(True)))).scalars().all()
    title = f"Updates from {agent.name}"
    out = []
    for admin in admins:
        conv = (await db.execute(select(Conversation).where(Conversation.user_id == admin.id, Conversation.agent_id == agent.id,
                                                            Conversation.title == title))).scalars().first()  # fmt: skip
        if conv is None:
            conv = Conversation(user_id=admin.id, agent_id=agent.id, title=title)
            db.add(conv)
            await db.flush()
        out.append(conv)
    return out


async def post_to_board(
    db: AsyncSession, agent: Agent, text: str, *, cards: list[dict[str, Any]] | None = None,
    conversation_id: int | None = None, run_id: int | None = None,
) -> list[Message]:  # fmt: skip
    """Add an assistant message from `agent` to the Board's chat(s). Caller commits."""
    msgs = []
    for conv in await board_conversations(db, agent, conversation_id):
        m = Message(conversation_id=conv.id, role="assistant", content=text.strip(), cards=cards or [], run_id=run_id)
        db.add(m)
        conv.updated_at = utcnow()
        msgs.append(m)
    await db.flush()
    await events.publish({"type": "board_post", "agent_id": agent.id, "agent": agent.name, "text": text.strip()[:4000]})
    return msgs
