"""One chat turn with an agent: history -> agent loop -> saved assistant message.

Runs as a background asyncio task so a closed browser tab doesn't lose the answer; the HTTP handler only relays
events from a queue. Partial text is flushed to the DB every couple of seconds so a reload shows progress.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.db import tenancy
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.llm import gateway
from app.llm.gateway import CallMeta, LLMError
from app.models import Agent, ChatProject, Conversation, Message, Role, Run, RunStatus, UploadedFile, User
from app.runtime.agent_loop import run_loop
from app.runtime.context import build_system
from app.services import files as files_svc
from app.services import mcp as mcp_svc
from app.services import memory
from app.services import skills as skills_svc
from app.services.agents import roster_text
from app.tools.base import ToolContext, granted, tools_for

log = logging.getLogger(__name__)

HISTORY_LIMIT = 100  # messages sent to the model per turn
# Older attachments share this budget (newest first); the rest become a one-line stub, so a chat with several big
# files never outgrows the model's context ("prompt is too long") and doesn't re-pay for them every turn.
OLD_FILES_CHAR_BUDGET = 150_000
OLD_IMAGES_KEPT = 3  # user turns (counting back) whose images are still sent
FLUSH_EVERY_S = 2.0
_running: set[asyncio.Task[None]] = set()


async def _history(db: Any, conversation_id: int, upto_id: int) -> list[dict[str, Any]]:
    """Conversation as Messages-API turns (files inlined as text/images)."""
    rows = list(
        (
            await db.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id, Message.id <= upto_id)
                .order_by(Message.id.desc())
                .limit(HISTORY_LIMIT)
            )
        ).scalars()
    )[::-1]
    file_ids = [a["id"] for m in rows for a in (m.attachments or [])]
    files = {f.id: f for f in (await db.execute(select(UploadedFile).where(UploadedFile.id.in_(file_ids)))).scalars()} if file_ids else {}
    # Which attachments go in full: everything on the newest user message, then older ones newest-first within budget.
    user_rows = [m for m in rows if m.role == "user"]
    newest_user = user_rows[-1].id if user_rows else None
    recent_image_turns = {m.id for m in user_rows[-OLD_IMAGES_KEPT:]}
    full_text: set[tuple[int, int]] = set()
    budget = OLD_FILES_CHAR_BUDGET
    for m in reversed(user_rows):
        for a in m.attachments or []:
            f = files.get(a["id"])
            if f is None or f.text is None:
                continue
            if m.id == newest_user or len(f.text) <= budget:
                full_text.add((m.id, f.id))
                if m.id != newest_user:
                    budget -= len(f.text)
    out: list[dict[str, Any]] = []
    for m in rows:
        if m.role == "assistant":
            if m.content.strip():
                out.append({"role": "assistant", "content": m.content})
            continue
        blocks: list[dict[str, Any]] = []
        for a in m.attachments or []:
            f = files.get(a["id"])
            if f is None:
                continue
            if f.mime in files_svc.IMAGE_TYPES:
                if m.id in recent_image_turns:
                    blocks.append(files_svc.image_block(f.path, f.mime))
                else:
                    blocks.append({"type": "text", "text": f'<image name="{f.filename}">(shown earlier in this chat)</image>'})
            elif f.text is not None:
                if (m.id, f.id) in full_text:
                    blocks.append({"type": "text", "text": f'<file name="{f.filename}">\n{f.text}\n</file>'})
                else:
                    blocks.append({"type": "text", "text": f'<file name="{f.filename}">(shown earlier in this chat; ask the person to '
                                                           f'attach it again if you need its exact text)</file>'})  # fmt: skip
        blocks.append({"type": "text", "text": m.content or "(see attached files)"})
        out.append({"role": "user", "content": blocks})
    while out and out[0]["role"] != "user":  # API needs a user turn first
        out.pop(0)
    return out


async def _make_title(conversation_id: int, agent_id: int, first_message: str) -> str | None:
    """Short chat title from the cheap model; falls back to the message start."""
    fallback = " ".join(first_message.split())[:60] or "New chat"
    try:
        text, _ = await gateway.complete(
            model=get_settings().model_cheap,
            system="You write very short chat titles (2-6 words, no quotes, no trailing period). Reply with the title only.",
            prompt=f"Title for a chat that starts with:\n\n{first_message[:2000]}",
            meta=CallMeta(agent_id=agent_id, conversation_id=conversation_id, purpose="title"),
            max_tokens=200,
        )
        return text.strip().strip('"').strip()[:80] or fallback
    except LLMError:
        return fallback


async def run_turn(conversation_id: int, user_message_id: int, assistant_message_id: int, emit: Any) -> None:
    """Generate the assistant reply for `user_message_id` into the placeholder `assistant_message_id`."""
    async with sessionmaker()() as db:
        conv = await db.get(Conversation, conversation_id, execution_options={"all_companies": True})
        assert conv is not None
        tenancy.set_company(conv.company_id)
        agent = await db.get(Agent, conv.agent_id)
        company = await tenancy.current_row(db)
        messages = await _history(db, conversation_id, user_message_id)
        assistant = await db.get(Message, assistant_message_id)
        assert agent is not None and assistant is not None
        first_user = (await db.execute(select(Message).where(Message.conversation_id == conversation_id, Message.role == "user").order_by(Message.id))).scalars().first()
        needs_title = conv.title == "New chat"
        user = await db.get(User, conv.user_id)
        assert user is not None
        user_id = user.id
        who = (f"You are chatting with {user.name} ({'admin, the Board' if user.role == Role.admin else 'staff member'}). "
               "Their latest message is your task for this turn: answer exactly that, in full, even if it differs from your usual duties.")
        team = await roster_text(db, agent.id)
        skill_text = await skills_svc.context_for(db, agent)
        project = await db.get(ChatProject, conv.project_id) if conv.project_id else None
        project_text = ""
        if project is not None and project.instructions.strip():
            project_text = (f"## Project: {project.emoji} {project.name}\nThis chat belongs to the project \"{project.name}\". "
                            f"Follow the project instructions:\n{project.instructions.strip()}")
        run = Run(agent_id=agent.id, trigger="chat", status=RunStatus.running, conversation_id=conversation_id, started_at=utcnow())
        db.add(run)
        agent.last_run_at = run.started_at
        await db.commit()
        run_id = run.id

    buffer: list[str] = []
    steps: dict[str, dict[str, Any]] = {}
    last_flush = time.monotonic()

    async def flush() -> None:
        async with sessionmaker()() as db:
            m = await db.get(Message, assistant_message_id)
            if m is not None:
                m.content = "".join(buffer)
                m.steps = list(steps.values())
                await db.commit()

    async def relay(event: dict[str, Any]) -> None:
        nonlocal last_flush
        if event["type"] == "text":
            buffer.append(event["text"])
        elif event["type"] == "step":
            steps[event["id"]] = {k: event[k] for k in ("id", "tool", "summary", "status", "input", "output") if k in event}
        await emit(event)
        if time.monotonic() - last_flush > FLUSH_EVERY_S:
            last_flush = time.monotonic()
            await flush()

    ctx = ToolContext(agent_id=agent.id, run_id=run_id, conversation_id=conversation_id, user_id=user_id, emit=relay, live_chat=True)
    system = build_system(agent, company, [who, team, skill_text, project_text, await memory.context_for(agent.id)])
    result = await run_loop(ctx, model=agent.model, system=system, messages=messages, tools=tools_for(granted(agent), agent.model) + await mcp_svc.agent_tool_defs(agent.tools))

    async with sessionmaker()() as db:
        m = await db.get(Message, assistant_message_id)
        conv = await db.get(Conversation, conversation_id)
        assert m is not None and conv is not None
        m.content = result.text or "".join(buffer).strip()
        m.steps = result.steps or list(steps.values())
        m.cards = ctx.cards
        m.cost_usd = round(result.cost_usd, 6)
        m.status = "error" if result.error and not m.content else "complete"
        m.error = result.error
        m.run_id = run_id
        conv.updated_at = utcnow()
        run = await db.get(Run, run_id)
        if run is not None:
            run.status = RunStatus.failed if m.status == "error" else RunStatus.succeeded
            run.steps_json, run.cost_usd, run.summary, run.error = m.steps, m.cost_usd, m.content[:4000], result.error
            run.finished_at = utcnow()
        await db.commit()
        await db.refresh(m)
        payload = message_out(m)
    await emit({"type": "done", "message": payload})

    if needs_title and first_user is not None:
        title = await _make_title(conversation_id, agent.id, first_user.content)
        async with sessionmaker()() as db:
            conv = await db.get(Conversation, conversation_id)
            if conv is not None and conv.title == "New chat":
                conv.title = title or conv.title
                await db.commit()
        await emit({"type": "title", "title": title})


def message_out(m: Message) -> dict[str, Any]:
    """API shape of a message."""
    return {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "attachments": m.attachments or [],
        "steps": m.steps or [],
        "cards": m.cards or [],
        "status": m.status,
        "error": m.error,
        "cost_usd": m.cost_usd,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def start_turn(conversation_id: int, user_message_id: int, assistant_message_id: int) -> asyncio.Queue[dict[str, Any] | None]:
    """Start the turn in the background; returns a queue of UI events (None = finished)."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def emit(event: dict[str, Any]) -> None:
        queue.put_nowait(event)

    async def runner() -> None:
        try:
            await run_turn(conversation_id, user_message_id, assistant_message_id, emit)
        except Exception:  # noqa: BLE001
            log.exception("chat turn crashed")
            async with sessionmaker()() as db:
                m = await db.get(Message, assistant_message_id)
                if m is not None and m.status == "streaming":
                    m.status, m.error = "error", "Something went wrong while answering. Please try again."
                    await db.commit()
                    await emit({"type": "done", "message": message_out(m)})
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(runner())
    _running.add(task)
    task.add_done_callback(_running.discard)
    return queue
