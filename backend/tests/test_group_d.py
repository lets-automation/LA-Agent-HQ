"""Group D: PowerPoint/Excel files, watchers, deep research, Telegram voice notes + agent routing, Slack/Discord/WhatsApp Board channels."""

from __future__ import annotations

import asyncio
import io
import json
from typing import Any

import httpx
import openpyxl
import pptx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Agent, Alert, Approval, ApprovalStatus, ChannelLink, Conversation, Deliverable, Lead, Message, ResearchJob, Task, User, Watcher
from app.runtime import queue
from app.runtime.executor import execute_tool
from app.services import channels, telegram, voice, watchers
from app.services.telegram import link_code
from app.tools.base import ToolContext
from tests.conftest import login
from tests.fakes import FakeAnthropic, last_user_text, reply, text
from tests.test_chat import ORIGIN


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


# --- finished files ---------------------------------------------------------------------------------------------------


async def test_slides_and_spreadsheet_download_as_real_files(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    marketer = await _agent(db, "Content Marketer")
    ctx = ToolContext(agent_id=marketer.id)
    out, is_error, _ = await execute_tool(ctx, "make_slides", {"title": "WhatsApp bot pitch", "subtitle": "For Surat jewellers", "slides": [
        {"title": "The problem", "bullets": ["Orders lost in chats", "Slow replies"], "notes": "Open with a story"},
        {"title": "Results", "chart": {"type": "column", "categories": ["Before", "After"], "series": [{"name": "Orders/day", "values": [12, 31]}]}},
        {"title": "Pricing", "table": {"columns": ["Plan", "Price"], "rows": [["Starter", "Rs 4,999/mo"]]}}]})  # fmt: skip
    assert not is_error and "3 slides" not in out and "(4 slides)" in out
    out, is_error, _ = await execute_tool(ctx, "make_spreadsheet", {"title": "Leads by month", "columns": ["Month", "Leads"],
                                                                     "rows": [["Oct", 10], ["Nov", "24"]], "chart_type": "line", "chart_y": ["Leads"]})  # fmt: skip
    assert not is_error and "with a line chart" in out
    bad, is_error, _ = await execute_tool(ctx, "make_spreadsheet", {"title": "x", "columns": ["A"], "rows": [], "chart_type": "bar", "chart_y": ["Nope"]})
    assert is_error and "not in the table" in bad

    deck, sheet = (await db.execute(select(Deliverable).order_by(Deliverable.id))).scalars().all()
    await login(client, admin.email)
    r = await client.get(f"/api/deliverables/{deck.id}/download?format=pptx")
    assert r.status_code == 200 and 'filename="WhatsApp bot pitch.pptx"' in r.headers["content-disposition"]
    prs = pptx.Presentation(io.BytesIO(r.content))
    assert len(prs.slides) == 4 and any(s.has_chart for s in prs.slides[2].shapes) and any(s.has_table for s in prs.slides[3].shapes)
    assert prs.slides[1].notes_slide.notes_text_frame.text == "Open with a story"
    r = await client.get(f"/api/deliverables/{sheet.id}/download?format=xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert len(wb.active._charts) == 1 and wb.active["B3"].value == 24  # numbers stay numbers
    listing = (await client.get(f"/api/deliverables/{deck.id}")).json()
    assert listing["preview"].startswith("Slides: The problem · Results · Pricing")


# --- watchers ---------------------------------------------------------------------------------------------------------


def test_page_text_strips_html_and_reads_feeds() -> None:
    page = "<html><head><style>x{}</style></head><body><script>bad()</script><h1>Plans</h1><p>Starter &amp; Pro: Rs 2,500</p></body></html>"
    assert watchers.page_text(page, "text/html") == "Plans\nStarter & Pro: Rs 2,500"
    feed = '<?xml version="1.0"?><rss><channel><item><title>Tender: CRM</title><link>https://t.example/1</link></item></channel></rss>'
    assert watchers.page_text(feed, "application/rss+xml") == "Tender: CRM https://t.example/1"


async def test_watcher_baseline_change_task_and_keyword(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    pages = iter(["Starter Rs 2,500\nPro Rs 4,000", "Starter Rs 2,999\nPro Rs 4,000", "Starter Rs 2,999\nPro Rs 4,000", "Now with AI agents!"])

    async def fake_fetch(_url: str) -> str:
        return next(pages)

    monkeypatch.setattr(watchers, "fetch_text", fake_fetch)
    await login(client, admin.email)
    analyst = await _agent(db, "Research Analyst")
    bad = await client.post("/api/watchers", json={"name": "Bad url", "url": "ftp://x.example.com/a", "every_minutes": 60}, headers=ORIGIN)
    assert bad.status_code == 400
    w = (await client.post("/api/watchers", json={"name": "WATI pricing", "url": "https://wati.example.com/pricing", "every_minutes": 60,
                                                  "action": "task", "agent_id": analyst.id, "instruction": "Compare with our prices."}, headers=ORIGIN)).json()  # fmt: skip
    first = (await client.post(f"/api/watchers/{w['id']}/check", headers=ORIGIN)).json()
    assert first["result"] == {"ok": True, "fired": False, "what": "Baseline saved."}
    second = (await client.post(f"/api/watchers/{w['id']}/check", headers=ORIGIN)).json()
    assert second["result"]["fired"] and "+ Starter Rs 2,999" in second["result"]["what"] and "- Starter Rs 2,500" in second["result"]["what"]
    task = await db.get(Task, second["result"]["task_id"])
    assert task.assignee_agent_id == analyst.id and "Compare with our prices." in task.description and "Rs 2,999" in task.description
    assert (await db.execute(select(Alert).where(Alert.kind == "watcher"))).scalars().one().title == "WATI pricing changed"
    third = (await client.post(f"/api/watchers/{w['id']}/check", headers=ORIGIN)).json()
    assert third["result"]["fired"] is False  # unchanged

    await client.patch(f"/api/watchers/{w['id']}", json={"condition": "contains", "keyword": "AI agents", "action": "alert"}, headers=ORIGIN)
    await queue.wait_idle()
    row = await db.get(Watcher, w["id"])
    await db.refresh(row)
    row.last_hash, row.last_text = "x", "Starter Rs 2,999"  # as if checked before
    await db.commit()
    fourth = (await client.post(f"/api/watchers/{w['id']}/check", headers=ORIGIN)).json()
    assert fourth["result"]["fired"] and fourth["result"]["what"] == "“AI agents” appeared."

    chief = await _agent(db, "Chief")
    out, is_error, _ = await execute_tool(ToolContext(agent_id=chief.id), "watcher_create", {"name": "Tenders", "url": "https://gem.example.gov.in/rss",
                                                                                              "agent": "Lead Hunter"})  # fmt: skip
    assert not is_error and "task for Lead Hunter" in out


async def test_watcher_respects_robots(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(200, text="<p>ok</p>", headers={"content-type": "text/html"})

    real = httpx.AsyncClient
    monkeypatch.setattr(watchers.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    watchers._robots.clear()
    assert await watchers.fetch_text("https://site.example.com/public") == "ok"
    with pytest.raises(watchers.WatcherError, match=r"robots\.txt"):
        await watchers.fetch_text("https://site.example.com/private/page")


# --- deep research ----------------------------------------------------------------------------------------------------


async def test_deep_research_runs_angles_in_parallel_and_posts_a_sourced_report(company: None, db: AsyncSession, admin: User,
                                                                                llm: FakeAnthropic) -> None:  # fmt: skip
    chief = await _agent(db, "Chief")
    conv = Conversation(user_id=admin.id, agent_id=chief.id, title="Research")
    db.add(conv)
    await db.commit()
    llm.respond_as("Research Analyst", lambda kw: reply(text(f"Findings for {last_user_text(kw).split('Your angle: ')[-1]} (source: https://src.example)")))
    llm.script(reply(text('["Market size in Gujarat", "Competitors"]')),  # plan
               reply(text("Agree: growing market. Conflict: none. Gap: prices.")),  # compare
               reply(text("# WhatsApp bots in Gujarat\n\nGrowing market ([src](https://src.example)).\n\n## Recommendations\n- Start with jewellers")))  # report
    out, is_error, _ = await execute_tool(ToolContext(agent_id=chief.id, conversation_id=conv.id), "deep_research",
                                          {"question": "How big is the WhatsApp automation market for Gujarat SMBs?"})  # fmt: skip
    assert not is_error and "started" in out
    await queue.wait_idle()
    job = (await db.execute(select(ResearchJob))).scalars().one()
    await db.refresh(job)
    assert job.status == "done" and [a["angle"] for a in job.angles] == ["Market size in Gujarat", "Competitors"]
    assert all(a["status"] == "done" and "src.example" in a["findings"] for a in job.angles)
    assert len(llm.calls_for("Research Analyst")) == 2
    offered = {t["name"] for t in llm.calls_for("Research Analyst")[0]["tools"]}
    assert "deep_research" not in offered and "send_whatsapp" not in offered  # researchers are read-only
    d = await db.get(Deliverable, job.deliverable_id)
    assert d.title.startswith("Research: How big") and "Recommendations" in d.content
    post = (await db.execute(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc()))).scalars().first()
    assert post.content.startswith("# WhatsApp bots in Gujarat") and post.cards[0] == {"kind": "research", "job_id": job.id, "title": d.title}


# --- Telegram: voice notes + talking to any agent ------------------------------------------------------------------------


@pytest.fixture()
def tg(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        return {"username": "la_hq_bot"} if method == "getMe" else True

    monkeypatch.setattr(get_settings(), "telegram_bot_token", "123:abc")
    monkeypatch.setattr(telegram, "call", fake_call)
    return calls


async def test_telegram_voice_note_and_agent_routing(company: None, db: AsyncSession, admin: User, llm: FakeAnthropic,
                                                     tg: list[tuple[str, dict[str, Any]]], monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    async def fake_download(file_id: str) -> bytes:
        assert file_id == "voice-1"
        return b"OggS..."

    async def fake_transcribe(data: bytes, *, suffix: str = ".ogg") -> tuple[str, str]:
        return "Aaje kaya leads baaki che?", "gu"

    monkeypatch.setattr(telegram, "download_file", fake_download)
    monkeypatch.setattr(voice, "transcribe", fake_transcribe)
    msg = {"chat": {"id": 7, "type": "private"}, "from": {"username": "f"}}
    await telegram.handle_update({"message": {**msg, "text": f"/start {link_code(admin.id)}"}})
    llm.script_for("Chief", reply(text("3 leads are waiting for follow-up.")))
    await telegram.handle_update({"message": {**msg, "voice": {"file_id": "voice-1", "duration": 3}}})
    while telegram._chat_tasks:  # the voice note is transcribed in the background, then starts the chat turn
        await asyncio.gather(*list(telegram._chat_tasks))
    sent = [p["text"] for m, p in tg if m == "sendMessage"]
    assert "🎙️ I heard: Aaje kaya leads baaki che?" in sent and sent[-1] == "3 leads are waiting for follow-up."
    assert "Aaje kaya leads baaki che?" in last_user_text(llm.calls_for("Chief")[0])

    await telegram.handle_update({"message": {**msg, "text": "/agent sales writer"}})
    assert tg[-1][1]["text"] == "You're now talking to Sales Writer."
    llm.script_for("Sales Writer", reply(text("Here's a follow-up draft.")))
    await telegram.handle_update({"message": {**msg, "text": "Draft a follow-up for Kiran Gems"}})
    for t in list(telegram._chat_tasks):
        await t
    assert tg[-1][1]["text"] == "Here's a follow-up draft."
    conv = (await db.execute(select(Conversation).where(Conversation.title == "Telegram chat with Sales Writer"))).scalars().one()
    assert conv.agent_id == (await _agent(db, "Sales Writer")).id


# --- Slack / Discord / WhatsApp Board channels -----------------------------------------------------------------------------


@pytest.fixture()
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str, list[dict[str, str]] | None]]:
    out: list[tuple[str, str, str, list[dict[str, str]] | None]] = []
    for name in ("slack", "discord", "whatsapp"):
        adapter = channels.ADAPTERS[name]

        async def fake_send(reply_to: str, text_: str, buttons: list[dict[str, str]] | None = None, _n: str = name) -> None:
            out.append((_n, reply_to, text_, buttons))

        monkeypatch.setattr(adapter, "send", fake_send)
        monkeypatch.setattr(type(adapter), "enabled", lambda self: True)
    return out


async def test_slack_and_discord_link_chat_and_approve(company: None, db: AsyncSession, admin: User, llm: FakeAnthropic, sent: list[Any]) -> None:
    slack, discord = channels.ADAPTERS["slack"], channels.ADAPTERS["discord"]
    dm = {"type": "message", "channel_type": "im", "user": "U1", "channel": "D1"}
    await slack.handle_envelope({"type": "events_api", "payload": {"event": {**dm, "text": "hello"}}})
    assert "Not connected" in sent[-1][2]
    await slack.handle_envelope({"type": "events_api", "payload": {"event": {**dm, "text": f"link {link_code(admin.id)}"}}})
    assert sent[-1][2].startswith("Connected")
    llm.script_for("Chief", reply(text("All good on Slack.")))
    await slack.handle_envelope({"type": "events_api", "payload": {"event": {**dm, "text": "status?"}}})
    assert sent[-1][:3] == ("slack", "D1", "All good on Slack.")

    writer = await _agent(db, "Sales Writer")
    approval = Approval(agent_id=writer.id, action_type="send_whatsapp", payload_json={"to": "+91 98250 11111", "message": "Hi"}, preview="WhatsApp: Hi")
    db.add(approval)
    await db.commit()
    await channels.on_event({"type": "approval_created", "approval_id": approval.id, "agent": "Sales Writer", "preview": "WhatsApp: Hi"})
    assert sent[-1][3] == channels.approval_buttons(approval.id)
    await slack.handle_envelope({"type": "interactive", "payload": {"type": "block_actions", "user": {"id": "U1"}, "channel": {"id": "D1"},
                                                                   "actions": [{"action_id": f"ap:{approval.id}:ok"}]}})  # fmt: skip
    await db.refresh(approval)
    assert approval.status == ApprovalStatus.executed and sent[-1][2].startswith("✅ Approved")

    await discord.handle_dispatch("MESSAGE_CREATE", {"author": {"id": "99"}, "channel_id": "C9", "content": f"link {link_code(admin.id)}"})
    await discord.handle_dispatch("MESSAGE_CREATE", {"author": {"id": "99"}, "channel_id": "C9", "content": "/agents"})
    assert sent[-1][0] == "discord" and "• Chief" in sent[-1][2] and "• Sales Writer" in sent[-1][2]
    await discord.handle_dispatch("MESSAGE_CREATE", {"author": {"id": "5", "bot": True}, "channel_id": "C9", "content": "ignored"})
    assert sent[-1][2].startswith("• Chief") or "• Chief" in sent[-1][2]
    assert len((await db.execute(select(ChannelLink))).scalars().all()) == 2


async def test_board_whatsapp_number_talks_to_agents_not_the_leads_inbox(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                                         llm: FakeAnthropic, sent: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    await login(client, admin.email)
    r = await client.post("/api/channels/whatsapp/link", json={"number": "+91 98250 00000"}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["linked"] is True
    assert (await client.get("/api/channels")).json()["whatsapp"]["linked"] is True
    monkeypatch.setattr(get_settings(), "whatsapp_inbound_token", "tok")
    llm.script_for("Chief", reply(text("Morning! 2 approvals are waiting.")))
    r = await client.post("/api/integrations/whatsapp/inbound", json={"from": "+919825000000", "message": "Good morning, anything for me?"},
                          headers={"Authorization": "Bearer tok"})  # fmt: skip
    assert r.json() == {"ok": True, "board": True}  # answered at once; the chat turn runs in the background
    await queue.wait_idle()
    assert sent[-1][:3] == ("whatsapp", "+91 98250 00000", "Morning! 2 approvals are waiting.")
    assert (await db.execute(select(Lead))).first() is None  # not treated as a lead

    writer = await _agent(db, "Sales Writer")
    approval = Approval(agent_id=writer.id, action_type="send_whatsapp", payload_json={"to": "+91 98250 11111", "message": "Hi"}, preview="WhatsApp: Hi")
    db.add(approval)
    await db.commit()
    await client.post("/api/integrations/whatsapp/inbound", json={"from": "+919825000000", "message": f"approve {approval.id}"},
                      headers={"Authorization": "Bearer tok"})  # fmt: skip
    await queue.wait_idle()
    await db.refresh(approval)
    assert approval.status == ApprovalStatus.executed and sent[-1][2].startswith("✅ Approved")
    await queue.wait_idle()
    assert json.dumps(sent)
