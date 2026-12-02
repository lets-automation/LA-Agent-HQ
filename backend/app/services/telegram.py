"""Telegram bot for the Board: alerts, approvals with ✅/❌ buttons, agent reports, and chat with the Chief.

Runs in the API process (long polling, so no public URL is needed): `run_forever()` polls getUpdates, and
`notify_forever()` forwards events (approval_created, alert, board_post) to every linked admin.
Linking: Settings → Plugins → Telegram gives a t.me deep link with a signed one-hour code; /start <code> links the chat.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import logging
import re
import time
from typing import Any

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, Approval, ApprovalStatus, Conversation, Message, Role, TelegramLink, User
from app.runtime import events

log = logging.getLogger(__name__)

API = "https://api.telegram.org"
MAX_TEXT = 4000
LINK_TTL_S = 3600
HELP = (
    "LA Agent HQ bot\n\n"
    "• Just type to chat with the Chief.\n"
    "• /approvals: pending actions with Approve / Reject buttons\n"
    "• /brief: today's company report\n"
    "• /new: start a fresh chat\n"
    "• /agents and /agent <name>: talk to another agent (voice notes work too)\n"
    "• /stop: disconnect this Telegram chat\n\n"
    "You'll also get new approvals, budget and plan-limit alerts, and agent reports here."
)

_bot_username: str | None = None
_client: httpx.AsyncClient | None = None
_chat_tasks: set[asyncio.Task[None]] = set()


class TelegramError(Exception):
    """Plain-language problem."""


def enabled() -> bool:
    return bool(get_settings().telegram_bot_token)


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=70)
    return _client


async def call(method: str, **params: Any) -> Any:
    """One Bot API call. Never logs the token."""
    token = get_settings().telegram_bot_token
    if not token:
        raise TelegramError("Telegram isn't set up (TELEGRAM_BOT_TOKEN).")
    try:
        r = await _http().post(f"{API}/bot{token}/{method}", json={k: v for k, v in params.items() if v is not None})
    except httpx.HTTPError as exc:
        raise TelegramError(f"Can't reach Telegram ({exc.__class__.__name__}).") from exc
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not data.get("ok"):
        raise TelegramError(str(data.get("description") or f"HTTP {r.status_code}"))
    return data.get("result")


async def bot_username() -> str | None:
    global _bot_username
    if _bot_username is None and enabled():
        with contextlib.suppress(TelegramError):
            _bot_username = (await call("getMe")).get("username")
    return _bot_username


# --------------------------------------------------------------------------------------------- linking


def _sig(user_id: int, exp: int) -> str:
    mac = hmac.new(get_settings().session_secret.encode(), f"tg:{user_id}:{exp}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")[:22]


def link_code(user_id: int) -> str:
    exp = int(time.time()) + LINK_TTL_S
    return f"{user_id}_{exp}_{_sig(user_id, exp)}"  # [A-Za-z0-9_-], < 64 chars: valid as a /start payload


def check_code(code: str) -> int | None:
    m = re.fullmatch(r"(\d+)_(\d+)_([A-Za-z0-9_-]{22})", code.strip())
    if not m:
        return None
    user_id, exp, sig = int(m[1]), int(m[2]), m[3]
    if exp < time.time() or not hmac.compare_digest(sig, _sig(user_id, exp)):
        return None
    return user_id


# --------------------------------------------------------------------------------------------- sending


def plain(text: str) -> str:
    """Agents write Markdown; Telegram gets readable plain text."""
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s*", "", text)
    text = re.sub(r"`{3}\w*\n?", "", text)
    return text.strip()


async def send(chat_id: int, text: str, *, buttons: list[list[dict[str, str]]] | None = None) -> None:
    body = plain(text) or "(empty)"
    chunks = [body[i : i + MAX_TEXT] for i in range(0, len(body), MAX_TEXT)][:5]
    for i, chunk in enumerate(chunks):
        markup = {"inline_keyboard": buttons} if buttons and i == len(chunks) - 1 else None
        await call("sendMessage", chat_id=chat_id, text=chunk, reply_markup=markup, disable_web_page_preview=True)


async def _admin_chats() -> list[int]:
    async with sessionmaker()() as db:
        rows = await db.execute(select(TelegramLink.chat_id).join(User, User.id == TelegramLink.user_id)
                                .where(User.active.is_(True), User.role == Role.admin))  # fmt: skip
        return [c for (c,) in rows.all()]


def _approval_buttons(approval_id: int) -> list[list[dict[str, str]]]:
    return [[{"text": "✅ Approve", "callback_data": f"ap:{approval_id}:ok"}, {"text": "❌ Reject", "callback_data": f"ap:{approval_id}:no"}]]


async def broadcast(text: str, *, buttons: list[list[dict[str, str]]] | None = None) -> int:
    sent = 0
    for chat_id in await _admin_chats():
        try:
            await send(chat_id, text, buttons=buttons)
            sent += 1
        except TelegramError as exc:
            log.warning("telegram send failed: %s", exc)
    return sent


_company_names: dict[int, str] = {}


async def _prefix(event: dict[str, Any]) -> str:
    """"[Client name] " for events from a client company (the founder's own company has no prefix)."""
    from app.db import tenancy
    from app.models import Company

    cid = event.get("company_id")
    if not cid or tenancy.is_primary_id(cid):
        return ""
    if cid not in _company_names:
        async with sessionmaker()() as db:
            c = await db.get(Company, cid)
            _company_names[cid] = c.name if c else f"Company {cid}"
    return f"[{_company_names[cid]}] "


async def on_event(event: dict[str, Any]) -> None:
    kind = event.get("type")
    if kind in ("approval_created", "alert", "board_post"):
        event = {**event, "_prefix": await _prefix(event)}
    if kind == "approval_created":
        who = event.get("agent") or "An agent"
        await broadcast(f"{event['_prefix']}🔔 {who} asks for approval (#{event.get('approval_id')}):\n\n{event.get('preview') or ''}",
                        buttons=_approval_buttons(int(event["approval_id"])))  # fmt: skip
    elif kind == "alert":
        icon = {"critical": "🛑", "warning": "⚠️"}.get(str(event.get("level")), "ℹ️")
        await broadcast(f"{event['_prefix']}{icon} {event.get('title')}\n{event.get('body') or ''}")
    elif kind == "board_post":
        await broadcast(f"{event['_prefix']}📋 {event.get('agent') or 'An agent'}:\n\n{str(event.get('text') or '')[:3500]}")


async def notify_forever() -> None:
    """Forward live events to Telegram (API process)."""
    async with events.subscribe() as q:
        while True:
            event = await q.get()
            try:
                await on_event(event)
            except Exception:  # noqa: BLE001 — notifications are best-effort
                log.warning("telegram notification failed", exc_info=True)


# --------------------------------------------------------------------------------------------- receiving


async def _link_for_chat(chat_id: int) -> tuple[TelegramLink, User] | None:
    async with sessionmaker()() as db:
        link = (await db.execute(select(TelegramLink).where(TelegramLink.chat_id == chat_id))).scalars().first()
        if link is None:
            return None
        user = await db.get(User, link.user_id)
        if user is None or not user.active:
            return None
        return link, user


async def _start(chat_id: int, username: str | None, code: str) -> str:
    user_id = check_code(code)
    if user_id is None:
        return "That link has expired or isn't valid. Open Settings → Plugins → Telegram in LA Agent HQ and tap Connect again."
    async with sessionmaker()() as db:
        user = await db.get(User, user_id)
        if user is None or not user.active or user.role != Role.admin:
            return "Only an active admin (the Board) can connect Telegram."
        for old in (await db.execute(select(TelegramLink).where((TelegramLink.user_id == user_id) | (TelegramLink.chat_id == chat_id)))).scalars():
            await db.delete(old)
        await db.flush()
        db.add(TelegramLink(user_id=user_id, chat_id=chat_id, username=username))
        await db.commit()
        name = user.name
    return f"Connected, {name}! 🎉\n\n{HELP}"


async def _pending_approvals(chat_id: int) -> None:
    async with sessionmaker()() as db:
        rows = list((await db.execute(select(Approval).where(Approval.status == ApprovalStatus.pending).order_by(Approval.id).limit(10))).scalars())
        agents = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    if not rows:
        await send(chat_id, "Nothing is waiting for approval. ✅")
        return
    for a in rows:
        await send(chat_id, f"#{a.id} from {agents.get(a.agent_id or 0, 'an agent')}:\n\n{a.preview}", buttons=_approval_buttons(a.id))


async def _decide(chat_id: int, callback_id: str, data: str, message: dict[str, Any]) -> None:
    from app.runtime.queue import commit_and_wake
    from app.services import approvals as approval_svc

    pair = await _link_for_chat(chat_id)
    m = re.fullmatch(r"ap:(\d+):(ok|no)", data)
    if pair is None or pair[1].role != Role.admin or m is None:
        await call("answerCallbackQuery", callback_query_id=callback_id, text="Not allowed.", show_alert=True)
        return
    user = pair[1]
    from app.db import tenancy

    async with sessionmaker()() as db:
        approval = await db.get(Approval, int(m[1]), execution_options={"all_companies": True})
        if approval is not None:
            tenancy.set_company(approval.company_id)  # decide it inside its own company
        if approval is None:
            await call("answerCallbackQuery", callback_query_id=callback_id, text="That request no longer exists.")
            return
        try:
            if m[2] == "ok":
                await approval_svc.approve(db, approval, user_id=user.id, comment="Approved from Telegram")
            else:
                await approval_svc.reject(db, approval, user_id=user.id, comment="Rejected from Telegram")
        except approval_svc.ApprovalError as exc:
            await call("answerCallbackQuery", callback_query_id=callback_id, text=str(exc)[:190], show_alert=True)
            return
        status, result, aid, agent_id = approval.status.value, approval.result, approval.id, approval.agent_id
        await commit_and_wake(db)
    await events.publish({"type": "approval_decided", "approval_id": aid, "status": status, "agent_id": agent_id})
    label = {"executed": "✅ Approved and done", "failed": "⚠️ Approved but it FAILED", "rejected": "❌ Rejected"}.get(status, status)
    await call("answerCallbackQuery", callback_query_id=callback_id, text=label[:190])
    with contextlib.suppress(TelegramError):
        original = str(message.get("text") or "")[:3000]
        await call("editMessageText", chat_id=chat_id, message_id=message.get("message_id"),
                   text=f"{original}\n\n{label}" + (f": {result[:500]}" if result and status != "rejected" else ""))  # fmt: skip


async def _chief_chat(chat_id: int, user: User, link: TelegramLink, text: str, *, fresh: bool = False) -> None:
    """Send the message to the Chief, or to the agent picked with /agent (same as the web chat), and reply."""
    from app.runtime.chat import start_turn

    async with sessionmaker()() as db:
        chief = await db.get(Agent, link.agent_id) if link.agent_id else None
        if chief is None or chief.status.value != "active":
            chief = (await db.execute(select(Agent).where(Agent.is_chief.is_(True)))).scalars().first()
        if chief is None:
            await send(chat_id, "There's no Chief agent yet.")
            return
        conv = await db.get(Conversation, link.conversation_id) if link.conversation_id and not fresh else None
        if conv is None or conv.user_id != user.id or conv.agent_id != chief.id:
            conv = Conversation(user_id=user.id, agent_id=chief.id, title="Telegram chat" if chief.is_chief else f"Telegram chat with {chief.name}")
            db.add(conv)
            await db.flush()
            row = await db.get(TelegramLink, link.id)
            if row is not None:
                row.conversation_id = conv.id
        busy = (await db.execute(select(Message.id).where(Message.conversation_id == conv.id, Message.status == "streaming"))).first()
        if busy:
            await send(chat_id, "Still answering your last message. One moment…")
            return
        user_msg = Message(conversation_id=conv.id, role="user", content=text.strip()[:20_000])
        assistant = Message(conversation_id=conv.id, role="assistant", content="", status="streaming")
        db.add_all([user_msg, assistant])
        conv.updated_at = utcnow()
        await db.commit()
        conv_id, user_msg_id, assistant_id = conv.id, user_msg.id, assistant.id

    queue = start_turn(conv_id, user_msg_id, assistant_id)

    async def typing() -> None:
        while True:
            with contextlib.suppress(TelegramError):
                await call("sendChatAction", chat_id=chat_id, action="typing")
            await asyncio.sleep(4.5)

    ticker = asyncio.create_task(typing())
    try:
        while await queue.get() is not None:
            pass
    finally:
        ticker.cancel()
    async with sessionmaker()() as db:
        m = await db.get(Message, assistant_id)
        answer = (m.content if m else "") or (m.error if m else "") or "(no answer)"
    await send(chat_id, answer)  # approvals it filed arrive as their own messages with buttons (approval_created)


async def download_file(file_id: str) -> bytes:
    """A Telegram file (e.g. a voice note) by id. Raises TelegramError."""
    if not file_id:
        raise TelegramError("That message had no file.")
    info = await call("getFile", file_id=file_id)
    path = (info or {}).get("file_path")
    if not path:
        raise TelegramError("Telegram didn't give the file.")
    try:
        r = await _http().get(f"{API}/file/bot{get_settings().telegram_bot_token}/{path}")
    except httpx.HTTPError as exc:
        raise TelegramError(f"Couldn't download the file ({exc.__class__.__name__}).") from exc
    if r.status_code >= 300 or len(r.content) > 20_000_000:
        raise TelegramError("Couldn't download the voice note.")
    return r.content


async def _voice_note(update: dict[str, Any], chat_id: int, file_id: str) -> None:
    """Transcribe a voice note, echo it, then handle it exactly like a typed message."""
    from app.services import voice as voice_svc

    try:
        await call("sendChatAction", chat_id=chat_id, action="typing")
        text, _lang = await voice_svc.transcribe(await download_file(file_id), suffix=".ogg")
    except (voice_svc.VoiceError, TelegramError) as exc:
        await send(chat_id, str(exc))
        return
    except Exception:  # noqa: BLE001
        log.exception("voice note failed")
        await send(chat_id, "Sorry, I couldn't process that voice note. Please type it instead.")
        return
    await send(chat_id, f"🎙️ I heard: {text}")
    msg = dict(update.get("message") or {})
    msg.pop("voice", None)
    msg.pop("audio", None)
    await handle_update({**update, "message": {**msg, "text": text}})


async def handle_update(update: dict[str, Any]) -> None:
    from app.db import tenancy

    async with sessionmaker()() as db:  # chat, /approvals and /brief work on the founder's own company
        tenancy.set_company(await tenancy.primary_id(db))
    if cb := update.get("callback_query"):
        msg = cb.get("message") or {}
        await _decide(int((msg.get("chat") or {}).get("id") or 0), cb.get("id", ""), str(cb.get("data") or ""), msg)
        return
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    text = str(msg.get("text") or "").strip()
    voice = msg.get("voice") or msg.get("audio")
    if chat.get("type") != "private" or not (text or voice):
        return
    chat_id = int(chat["id"])
    if voice and not text:  # a voice note: transcribe in the background (polling keeps going), then treat it as text
        if await _link_for_chat(chat_id) is None:
            await send(chat_id, "This chat isn't connected. Open Settings → Plugins → Telegram in LA Agent HQ and tap Connect.")
            return
        task = asyncio.create_task(_voice_note(update, chat_id, str(voice.get("file_id") or "")))
        _chat_tasks.add(task)
        task.add_done_callback(_chat_tasks.discard)
        return
    if text.startswith("/start"):
        code = text.partition(" ")[2]
        await send(chat_id, await _start(chat_id, (msg.get("from") or {}).get("username"), code) if code else
                   "Open Settings → Plugins → Telegram in LA Agent HQ and tap Connect to link this chat.")  # fmt: skip
        return
    pair = await _link_for_chat(chat_id)
    if pair is None:
        await send(chat_id, "This chat isn't connected. Open Settings → Plugins → Telegram in LA Agent HQ and tap Connect.")
        return
    link, user = pair
    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if command == "/help":
        await send(chat_id, HELP)
    elif command == "/approvals":
        await _pending_approvals(chat_id)
    elif command == "/brief":
        from app.tools.reports import build_report

        await send(chat_id, await build_report("today"))
    elif command == "/stop":
        async with sessionmaker()() as db:
            row = await db.get(TelegramLink, link.id)
            if row is not None:
                await db.delete(row)
                await db.commit()
        await send(chat_id, "Disconnected. You won't get messages here any more.")
    elif command == "/agents":
        async with sessionmaker()() as db:
            agents = (await db.execute(select(Agent).where(Agent.status == AgentStatus.active).order_by(Agent.is_chief.desc(), Agent.name))).scalars()
            listing = "\n".join(f"• {a.name}: {a.title or 'agent'}" for a in agents)
        await send(chat_id, f"{listing}\n\n/agent <name> to talk to one (/agent Chief to go back).")
    elif command == "/agent":
        name = text.partition(" ")[2].strip()
        async with sessionmaker()() as db:
            agent = (await db.execute(select(Agent).where(Agent.name.ilike(name)))).scalars().first() if name else None
            row = await db.get(TelegramLink, link.id)
            if agent is None or row is None:
                await send(chat_id, f"No agent called {name!r}. Try /agents.")
                return
            row.agent_id, row.conversation_id = (None if agent.is_chief else agent.id), None
            await db.commit()
        await send(chat_id, f"You're now talking to {agent.name}.")
    elif command == "/new":
        await send(chat_id, "OK, your next message starts a fresh chat.")
        async with sessionmaker()() as db:
            row = await db.get(TelegramLink, link.id)
            if row is not None:
                row.conversation_id = None
                await db.commit()
    elif command:
        await send(chat_id, HELP)
    else:
        task = asyncio.create_task(_chief_chat(chat_id, user, link, text))  # don't block polling while the Chief thinks
        _chat_tasks.add(task)
        task.add_done_callback(_chat_tasks.discard)


async def run_forever() -> None:
    """Long-poll Telegram for messages and button presses (API process)."""
    offset: int | None = None
    with contextlib.suppress(TelegramError):
        await call("deleteWebhook", drop_pending_updates=False)  # polling and webhooks don't mix
    while True:
        try:
            updates = await call("getUpdates", offset=offset, timeout=50, allowed_updates=["message", "callback_query"])
            for update in updates or []:
                offset = int(update["update_id"]) + 1
                try:
                    await handle_update(update)
                except Exception:  # noqa: BLE001
                    log.exception("telegram update failed")
        except asyncio.CancelledError:
            raise
        except TelegramError as exc:
            log.warning("telegram polling: %s (retrying in 10 s)", exc)
            await asyncio.sleep(10)
        except Exception:  # noqa: BLE001
            log.exception("telegram polling crashed (retrying in 10 s)")
            await asyncio.sleep(10)
