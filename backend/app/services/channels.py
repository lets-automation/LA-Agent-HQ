"""Board chat channels beyond Telegram: Slack (Socket Mode), Discord (gateway bot) and WhatsApp (the Board's own
number). Same behaviour as the Telegram bot: link with a one-hour code, chat with the Chief or any agent
(`/agent <name>`), `/approvals` with Approve/Reject buttons, `/brief`, `/new`, and alerts/approvals/reports pushed
to every linked channel. Runs in the API process; Slack and Discord need no public URL.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from typing import Any

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, Approval, ApprovalStatus, ChannelLink, Conversation, Message, Role, User
from app.runtime import events

log = logging.getLogger(__name__)

HELP = (
    "LA Agent HQ\n• Type to chat (with the Chief unless you pick someone else)\n• /agents: the team\n• /agent <name>: talk to "
    "that agent (/agent Chief to go back)\n• /approvals: pending actions with buttons\n• /brief: today's report\n• /new: fresh chat"
)
Button = dict[str, str]  # {"label", "data"}


# --------------------------------------------------------------------------------------------- shared core


async def link_by_code(channel: str, external_id: str, reply_to: str, code: str) -> str:
    from app.services.telegram import check_code

    user_id = check_code(code)
    if user_id is None:
        return "That code has expired or isn't valid. Get a new one in Settings → Plugins → Chat channels."
    async with sessionmaker()() as db:
        user = await db.get(User, user_id)
        if user is None or not user.active or user.role != Role.admin:
            return "Only an active admin (the Board) can connect."
        for old in (await db.execute(select(ChannelLink).where((ChannelLink.channel == channel) &
                                                                ((ChannelLink.external_id == external_id) | (ChannelLink.user_id == user_id))))).scalars():  # fmt: skip
            await db.delete(old)
        await db.flush()
        db.add(ChannelLink(channel=channel, external_id=external_id, reply_to=reply_to, user_id=user_id))
        await db.commit()
        return f"Connected, {user.name}! 🎉\n\n{HELP}"


async def chat_turn(user_id: int, agent_id: int | None, conversation_id: int | None, text: str, channel: str) -> tuple[str, int | None]:
    """One chat turn with an agent (the Chief by default), like the web chat. Returns (answer, conversation id)."""
    from app.runtime.chat import start_turn

    async with sessionmaker()() as db:
        agent = await db.get(Agent, agent_id) if agent_id else None
        if agent is None or agent.status != AgentStatus.active:
            agent = (await db.execute(select(Agent).where(Agent.is_chief.is_(True)))).scalars().first()
        if agent is None:
            return "There's no Chief agent yet.", None
        conv = await db.get(Conversation, conversation_id) if conversation_id else None
        if conv is None or conv.user_id != user_id or conv.agent_id != agent.id:
            conv = Conversation(user_id=user_id, agent_id=agent.id, title=f"{channel.title()} chat with {agent.name}")
            db.add(conv)
            await db.flush()
        if (await db.execute(select(Message.id).where(Message.conversation_id == conv.id, Message.status == "streaming"))).first():
            return "Still answering your last message. One moment…", conv.id
        user_msg = Message(conversation_id=conv.id, role="user", content=text.strip()[:20_000])
        assistant = Message(conversation_id=conv.id, role="assistant", content="", status="streaming")
        db.add_all([user_msg, assistant])
        conv.updated_at = utcnow()
        await db.commit()
        conv_id, user_msg_id, assistant_id = conv.id, user_msg.id, assistant.id
    queue = start_turn(conv_id, user_msg_id, assistant_id)
    while await queue.get() is not None:
        pass
    async with sessionmaker()() as db:
        m = await db.get(Message, assistant_id)
        return ((m.content or m.error) if m else "") or "(no answer)", conv_id


async def pending_approvals() -> list[tuple[str, list[Button]]]:
    async with sessionmaker()() as db:
        rows = list((await db.execute(select(Approval).where(Approval.status == ApprovalStatus.pending).order_by(Approval.id).limit(10))).scalars())
        names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    if not rows:
        return [("Nothing is waiting for approval. ✅", [])]
    return [(f"#{a.id} from {names.get(a.agent_id or 0, 'an agent')}:\n\n{a.preview}", approval_buttons(a.id)) for a in rows]


def approval_buttons(approval_id: int) -> list[Button]:
    return [{"label": "✅ Approve", "data": f"ap:{approval_id}:ok"}, {"label": "❌ Reject", "data": f"ap:{approval_id}:no"}]


async def decide(user_id: int, data: str, channel: str) -> str:
    """Approve/Reject from a button. Returns the status line to show."""
    from app.db import tenancy
    from app.runtime.queue import commit_and_wake
    from app.services import approvals as approval_svc

    m = re.fullmatch(r"ap:(\d+):(ok|no)", data or "")
    async with sessionmaker()() as db:
        user = await db.get(User, user_id)
        if m is None or user is None or user.role != Role.admin:
            return "Not allowed."
        approval = await db.get(Approval, int(m[1]), execution_options={"all_companies": True})
        if approval is None:
            return "That request no longer exists."
        tenancy.set_company(approval.company_id)
        try:
            if m[2] == "ok":
                await approval_svc.approve(db, approval, user_id=user.id, comment=f"Approved from {channel.title()}")
            else:
                await approval_svc.reject(db, approval, user_id=user.id, comment=f"Rejected from {channel.title()}")
        except approval_svc.ApprovalError as exc:
            return str(exc)
        status, result, aid, agent_id = approval.status.value, approval.result, approval.id, approval.agent_id
        await commit_and_wake(db)
    await events.publish({"type": "approval_decided", "approval_id": aid, "status": status, "agent_id": agent_id})
    label = {"executed": "✅ Approved and done", "failed": "⚠️ Approved but it FAILED", "rejected": "❌ Rejected"}.get(status, status)
    return label + (f": {result[:300]}" if result and status != "rejected" else "")


async def handle_text(link: ChannelLink, text: str) -> list[tuple[str, list[Button]]]:
    """A message from a linked Board member → the replies to send back."""
    from app.db import tenancy

    async with sessionmaker()() as db:
        tenancy.set_company(await tenancy.primary_id(db))
    text = text.strip()
    command, _, rest = text.partition(" ")
    command = command.lower() if text.startswith("/") else ""
    if command == "/help":
        return [(HELP, [])]
    if command == "/approvals":
        return await pending_approvals()
    if command == "/brief":
        from app.tools.reports import build_report

        return [(await build_report("today"), [])]
    if command in ("/agents", "/team"):
        async with sessionmaker()() as db:
            agents = (await db.execute(select(Agent).where(Agent.status == AgentStatus.active).order_by(Agent.is_chief.desc(), Agent.name))).scalars()
            return [("\n".join(f"• {a.name}: {a.title or 'agent'}" for a in agents) + "\n\n/agent <name> to talk to one.", [])]
    if command in ("/agent", "/new"):
        async with sessionmaker()() as db:
            row = await db.get(ChannelLink, link.id)
            if row is None:
                return [("Not connected.", [])]
            if command == "/agent":
                agent = (await db.execute(select(Agent).where(Agent.name.ilike(rest.strip())))).scalars().first() if rest.strip() else None
                if agent is None:
                    return [(f"No agent called {rest.strip()!r}. Try /agents.", [])]
                row.agent_id = None if agent.is_chief else agent.id
                reply = f"You're now talking to {agent.name}."
            else:
                reply = "OK, your next message starts a fresh chat."
            row.conversation_id = None
            await db.commit()
        return [(reply, [])]
    if command:
        return [(HELP, [])]
    answer, conv_id = await chat_turn(link.user_id, link.agent_id, link.conversation_id, text, link.channel)
    async with sessionmaker()() as db:
        row = await db.get(ChannelLink, link.id)
        if row is not None and conv_id:
            row.conversation_id = conv_id
            await db.commit()
    return [(answer, [])]


async def find_link(channel: str, external_id: str) -> ChannelLink | None:
    async with sessionmaker()() as db:
        link = (await db.execute(select(ChannelLink).where(ChannelLink.channel == channel, ChannelLink.external_id == external_id))).scalars().first()
        if link is None:
            return None
        user = await db.get(User, link.user_id)
        return link if user is not None and user.active else None


def plain(text: str) -> str:
    from app.services.telegram import plain as tg_plain

    return tg_plain(text)


# --------------------------------------------------------------------------------------------- adapters


class Adapter:
    name = ""

    def enabled(self) -> bool:
        return False

    async def send(self, reply_to: str, text: str, buttons: list[Button] | None = None) -> None:
        raise NotImplementedError

    async def run_forever(self) -> None:
        return None


class SlackAdapter(Adapter):
    """Slack Socket Mode (apps.connections.open → WebSocket); messages are sent with chat.postMessage."""

    name = "slack"
    api = "https://slack.com/api"

    def enabled(self) -> bool:
        s = get_settings()
        return bool(s.slack_bot_token and s.slack_app_token)

    async def _call(self, method: str, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(f"{self.api}/{method}", json=payload, headers={"Authorization": f"Bearer {token}"})
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if not data.get("ok"):
            raise RuntimeError(f"Slack {method}: {data.get('error') or r.status_code}")
        return data

    async def send(self, reply_to: str, text: str, buttons: list[Button] | None = None) -> None:
        body = plain(text)
        for i in range(0, max(len(body), 1), 3500):
            payload: dict[str, Any] = {"channel": reply_to, "text": body[i : i + 3500]}
            if buttons and i + 3500 >= len(body):
                payload["blocks"] = [{"type": "section", "text": {"type": "mrkdwn", "text": body[i : i + 3500] or " "}},
                                     {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": b["label"]},
                                                                       "action_id": b["data"], "value": b["data"]} for b in buttons]}]  # fmt: skip
            await self._call("chat.postMessage", get_settings().slack_bot_token, payload)

    async def handle_envelope(self, env: dict[str, Any]) -> None:
        kind, payload = env.get("type"), env.get("payload") or {}
        if kind == "events_api":
            ev = payload.get("event") or {}
            if ev.get("type") != "message" or ev.get("channel_type") != "im" or ev.get("bot_id") or ev.get("subtype"):
                return
            user, channel, text = str(ev.get("user") or ""), str(ev.get("channel") or ""), str(ev.get("text") or "").strip()
            if text.lower().startswith("link "):
                await self.send(channel, await link_by_code("slack", user, channel, text[5:].strip()))
                return
            link = await find_link("slack", user)
            if link is None:
                await self.send(channel, "Not connected. Open Settings → Plugins → Chat channels in LA Agent HQ and send me: link <code>")
                return
            for reply, buttons in await handle_text(link, text):
                await self.send(link.reply_to or channel, reply, buttons)
        elif kind == "interactive" and payload.get("type") == "block_actions":
            user = str((payload.get("user") or {}).get("id") or "")
            link = await find_link("slack", user)
            action = (payload.get("actions") or [{}])[0]
            label = await decide(link.user_id, str(action.get("action_id") or ""), "slack") if link else "Not allowed."
            await self.send(str((payload.get("channel") or {}).get("id") or (link.reply_to if link else "")), label)

    async def run_forever(self) -> None:
        import websockets

        while True:
            try:
                url = (await self._call("apps.connections.open", get_settings().slack_app_token, {}))["url"]
                async with websockets.connect(url, max_size=8 * 1024 * 1024) as ws:
                    async for raw in ws:
                        env = json.loads(raw)
                        if env.get("envelope_id"):
                            await ws.send(json.dumps({"envelope_id": env["envelope_id"]}))
                        if env.get("type") == "disconnect":
                            break
                        task = asyncio.create_task(self.handle_envelope(env))
                        _tasks.add(task)
                        task.add_done_callback(_tasks.discard)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.warning("slack socket mode: reconnecting in 10 s", exc_info=True)
                await asyncio.sleep(10)


class DiscordAdapter(Adapter):
    """Discord gateway (DMs to the bot) + REST for replies; buttons arrive as interactions."""

    name = "discord"
    api = "https://discord.com/api/v10"

    def enabled(self) -> bool:
        return bool(get_settings().discord_bot_token)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bot {get_settings().discord_bot_token}", "User-Agent": "LA-Agent-HQ (internal, 1.0)"}

    async def send(self, reply_to: str, text: str, buttons: list[Button] | None = None) -> None:
        body = plain(text) or "(empty)"
        async with httpx.AsyncClient(timeout=20) as client:
            for i in range(0, len(body), 1900):
                payload: dict[str, Any] = {"content": body[i : i + 1900]}
                if buttons and i + 1900 >= len(body):
                    payload["components"] = [{"type": 1, "components": [{"type": 2, "style": 3 if b["data"].endswith(":ok") else 4,
                                                                         "label": b["label"], "custom_id": b["data"]} for b in buttons]}]  # fmt: skip
                r = await client.post(f"{self.api}/channels/{reply_to}/messages", json=payload, headers=self._headers())
                if r.status_code >= 300:
                    raise RuntimeError(f"Discord send: HTTP {r.status_code} {r.text[:200]}")

    async def handle_dispatch(self, kind: str, d: dict[str, Any]) -> None:
        if kind == "MESSAGE_CREATE":
            author = d.get("author") or {}
            if d.get("guild_id") or author.get("bot"):
                return
            user, channel, text = str(author.get("id") or ""), str(d.get("channel_id") or ""), str(d.get("content") or "").strip()
            if text.lower().startswith("link "):
                await self.send(channel, await link_by_code("discord", user, channel, text[5:].strip()))
                return
            link = await find_link("discord", user)
            if link is None:
                await self.send(channel, "Not connected. Open Settings → Plugins → Chat channels in LA Agent HQ and send me: link <code>")
                return
            for reply, buttons in await handle_text(link, text):
                await self.send(link.reply_to or channel, reply, buttons)
        elif kind == "INTERACTION_CREATE" and d.get("type") == 3:
            user = str(((d.get("member") or {}).get("user") or d.get("user") or {}).get("id") or "")
            link = await find_link("discord", user)
            label = await decide(link.user_id, str((d.get("data") or {}).get("custom_id") or ""), "discord") if link else "Not allowed."
            async with httpx.AsyncClient(timeout=20) as client:
                await client.post(f"{self.api}/interactions/{d.get('id')}/{d.get('token')}/callback",
                                  json={"type": 4, "data": {"content": label[:1900]}}, headers=self._headers())  # fmt: skip

    async def run_forever(self) -> None:
        import websockets

        while True:
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    url = (await client.get(f"{self.api}/gateway/bot", headers=self._headers())).json()["url"]
                async with websockets.connect(f"{url}?v=10&encoding=json", max_size=8 * 1024 * 1024) as ws:
                    hello = json.loads(await ws.recv())
                    interval = hello["d"]["heartbeat_interval"] / 1000
                    seq: dict[str, Any] = {"s": None}

                    async def beat(sock: Any = ws, every: float = interval, state: dict[str, Any] = seq) -> None:
                        while True:
                            await asyncio.sleep(every)
                            await sock.send(json.dumps({"op": 1, "d": state["s"]}))

                    beater = asyncio.create_task(beat())
                    await ws.send(json.dumps({"op": 2, "d": {"token": get_settings().discord_bot_token, "intents": 1 << 12,
                                                             "properties": {"os": "linux", "browser": "la-agent-hq", "device": "la-agent-hq"}}}))  # fmt: skip
                    try:
                        async for raw in ws:
                            msg = json.loads(raw)
                            if msg.get("s") is not None:
                                seq["s"] = msg["s"]
                            if msg.get("op") == 0:
                                task = asyncio.create_task(self.handle_dispatch(str(msg.get("t")), msg.get("d") or {}))
                                _tasks.add(task)
                                task.add_done_callback(_tasks.discard)
                            elif msg.get("op") in (7, 9):  # reconnect / invalid session
                                break
                    finally:
                        beater.cancel()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.warning("discord gateway: reconnecting in 10 s", exc_info=True)
                await asyncio.sleep(10)


class WhatsAppAdapter(Adapter):
    """The Board's own WhatsApp number: inbound arrives through the WhatsApp webhooks (api/integrations.py),
    replies go out through the same sender as outreach (no approval: it's the Board talking to its own team)."""

    name = "whatsapp"

    def enabled(self) -> bool:
        s = get_settings()
        return bool((s.whatsapp_cloud_token and s.whatsapp_phone_number_id) or s.whatsapp_webhook_url)

    async def send(self, reply_to: str, text: str, buttons: list[Button] | None = None) -> None:
        from app.tools.outreach import WhatsAppInput, send_raw

        body = plain(text)
        ids = {b["data"].split(":")[1] for b in buttons or []}
        if ids:
            n = next(iter(ids))
            body += f"\n\nReply 'approve {n}' or 'reject {n}'."
        await send_raw(WhatsAppInput(to=reply_to, message=body[:4000]))


ADAPTERS: dict[str, Adapter] = {"slack": SlackAdapter(), "discord": DiscordAdapter(), "whatsapp": WhatsAppAdapter()}
_tasks: set[asyncio.Task[None]] = set()


async def handle_whatsapp_from_board(link: ChannelLink, text: str) -> None:
    """Inbound WhatsApp from a linked Board number (instead of the lead flow). 'approve 12' / 'reject 12' work too."""
    m = re.fullmatch(r"(approve|reject)\s+#?(\d+)", text.strip().lower())
    adapter = ADAPTERS["whatsapp"]
    if m:
        label = await decide(link.user_id, f"ap:{m[2]}:{'ok' if m[1] == 'approve' else 'no'}", "whatsapp")
        await adapter.send(link.reply_to, label)
        return
    for reply, buttons in await handle_text(link, text):
        await adapter.send(link.reply_to, reply, buttons)


async def on_event(event: dict[str, Any]) -> None:
    """Push approvals, alerts and reports to every linked Board channel."""
    from app.services.telegram import _prefix

    kind = event.get("type")
    if kind not in ("approval_created", "alert", "board_post"):
        return
    prefix = await _prefix(event)
    buttons: list[Button] = []
    if kind == "approval_created":
        text = f"{prefix}🔔 {event.get('agent') or 'An agent'} asks for approval (#{event.get('approval_id')}):\n\n{event.get('preview') or ''}"
        buttons = approval_buttons(int(event["approval_id"]))
    elif kind == "alert":
        icon = {"critical": "🛑", "warning": "⚠️"}.get(str(event.get("level")), "ℹ️")
        text = f"{prefix}{icon} {event.get('title')}\n{event.get('body') or ''}"
    else:
        text = f"{prefix}📋 {event.get('agent') or 'An agent'}:\n\n{str(event.get('text') or '')[:3500]}"
    async with sessionmaker()() as db:
        links = list((await db.execute(select(ChannelLink).join(User, User.id == ChannelLink.user_id)
                                       .where(User.active.is_(True), User.role == Role.admin))).scalars())  # fmt: skip
    for link in links:
        adapter = ADAPTERS.get(link.channel)
        if adapter is None or not adapter.enabled():
            continue
        try:
            await adapter.send(link.reply_to, text, buttons)
        except Exception as exc:  # noqa: BLE001 — notifications are best-effort
            log.warning("%s notification failed: %s", link.channel, exc)


async def notify_forever() -> None:
    async with events.subscribe() as q:
        while True:
            event = await q.get()
            with contextlib.suppress(Exception):
                await on_event(event)


def background_tasks() -> list[Any]:
    """Coroutines to run in the API lifespan for the configured channels."""
    jobs: list[Any] = [a.run_forever() for a in (ADAPTERS["slack"], ADAPTERS["discord"]) if a.enabled()]
    if jobs or ADAPTERS["whatsapp"].enabled():
        jobs.append(notify_forever())
    return jobs
