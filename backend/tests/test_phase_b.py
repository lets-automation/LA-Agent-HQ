"""Phase B: two-way WhatsApp + follow-up sequences, routines, Telegram bot."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import utcnow
from app.models import Agent, Alert, Approval, ApprovalStatus, Conversation, Lead, LeadMessage, LeadStatus, Routine, Task, TelegramLink, User
from app.runtime import queue, scheduler
from app.services import outreach, telegram
from app.tools import outreach as outreach_tool
from app.tools.base import ToolContext
from app.tools.outreach import WhatsAppInput
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN
from tests.test_runtime import at

TOKEN = "inbound-secret"


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def _lead(db: AsyncSession, **kw: Any) -> Lead:
    from app.services.leads import refresh_keys

    lead = Lead(company=kw.pop("company", "Kiran Gems"), city="Surat", phone=kw.pop("phone", "+91 98250 11111"), **kw)
    refresh_keys(lead)
    db.add(lead)
    await db.commit()
    return lead


# --- incoming WhatsApp -----------------------------------------------------------------------------------------------


async def test_generic_inbound_reply_marks_lead_and_creates_reply_task(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    body = {"from": "+91 98250 11111", "message": "Interested! What does it cost?", "id": "m1"}
    assert (await client.post("/api/integrations/whatsapp/inbound", json=body)).status_code == 404  # not enabled
    monkeypatch.setattr(get_settings(), "whatsapp_inbound_token", TOKEN)
    assert (await client.post("/api/integrations/whatsapp/inbound", json=body, headers={"Authorization": "Bearer nope"})).status_code == 401

    lead = await _lead(db, status=LeadStatus.contacted, followup_step=1, next_followup_at=utcnow() + timedelta(hours=5))
    db.add(LeadMessage(lead_id=lead.id, channel="whatsapp", direction="out", body="Namaste, can we automate your orders?"))
    await db.commit()
    auth = {"Authorization": f"Bearer {TOKEN}"}
    r = (await client.post("/api/integrations/whatsapp/inbound", json=body, headers=auth)).json()
    assert r["lead_id"] == lead.id and not r["duplicate"] and r["task_id"]
    await db.refresh(lead)
    assert lead.status == LeadStatus.replied and lead.followup_step == 0 and lead.next_followup_at is None  # sequence stopped
    task = await db.get(Task, r["task_id"])
    writer = await _agent(db, "Sales Writer")
    assert task.assignee_agent_id == writer.id and task.title == "Reply to Kiran Gems on WhatsApp"
    assert "US (whatsapp): Namaste" in task.description and "THEM (whatsapp): Interested!" in task.description
    assert (await db.execute(select(Alert).where(Alert.kind == "lead"))).scalars().one().title == "Kiran Gems replied on WhatsApp"

    again = (await client.post("/api/integrations/whatsapp/inbound", json=body, headers=auth)).json()
    assert again["duplicate"]  # webhook retry
    more = (await client.post("/api/integrations/whatsapp/inbound", json={**body, "id": "m2", "message": "Also Gujarati please"}, headers=auth)).json()
    assert more["task_id"] == task.id  # same open reply task, new message added as a comment
    assert len((await db.execute(select(Task))).scalars().all()) == 1

    # A number we don't know becomes a new lead.
    new = (await client.post("/api/integrations/whatsapp/inbound", json={"from": "9876500000", "message": "Hi", "name": "Shree Textiles"},
                             headers=auth)).json()  # fmt: skip
    created = await db.get(Lead, new["lead_id"])
    assert created.company == "Shree Textiles" and created.status == LeadStatus.replied and created.created_by == "inbound:whatsapp"

    await login(client, (await _admin(db)).email)
    convo = (await client.get(f"/api/leads/{lead.id}/messages")).json()
    assert [m["direction"] for m in convo["messages"]] == ["out", "in", "in"]


async def _admin(db: AsyncSession) -> User:
    from app.models import Role
    from tests.conftest import _make_user

    existing = (await db.execute(select(User).where(User.role == Role.admin))).scalars().first()
    return existing or await _make_user(db, "founder@example.com", Role.admin)


async def test_meta_webhook_verify_and_signature(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(get_settings(), "whatsapp_verify_token", "verify-me")
    monkeypatch.setattr(get_settings(), "whatsapp_app_secret", "app-secret")
    ok = await client.get("/api/integrations/whatsapp/meta", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    assert (await client.get("/api/integrations/whatsapp/meta", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"})).status_code == 403

    payload = {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": "919825011111", "profile": {"name": "Kiran"}}],
        "messages": [{"from": "919825011111", "id": "wamid.1", "type": "text", "text": {"body": "Yes, call me"}},
                     {"from": "919825011111", "id": "wamid.2", "type": "interactive", "interactive": {"button_reply": {"title": "Book a demo"}}}],
    }}]}]}  # fmt: skip
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"app-secret", raw, hashlib.sha256).hexdigest()
    bad = await client.post("/api/integrations/whatsapp/meta", content=raw, headers={"X-Hub-Signature-256": "sha256=0", "Content-Type": "application/json"})
    assert bad.status_code == 401
    r = await client.post("/api/integrations/whatsapp/meta", content=raw, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.json() == {"ok": True, "handled": 2}
    bodies = [m.body for m in (await db.execute(select(LeadMessage).order_by(LeadMessage.id))).scalars()]
    assert bodies == ["Yes, call me", "Book a demo"]


# --- follow-up sequence ----------------------------------------------------------------------------------------------


async def test_followup_sequence_schedules_dispatches_and_stops(company: None, db: AsyncSession) -> None:
    lead = await _lead(db, status=LeadStatus.drafted)
    await outreach.record_sent(lead.id, "whatsapp", "First touch")
    await db.refresh(lead)
    assert lead.status == LeadStatus.contacted and lead.followup_step == 1
    assert timedelta(hours=23, minutes=59) < lead.next_followup_at - utcnow() <= timedelta(hours=24)

    lead.next_followup_at = utcnow() - timedelta(minutes=1)  # due now
    await db.commit()
    created = await outreach.dispatch_due_followups()
    assert len(created) == 1
    task = await db.get(Task, created[0])
    assert task.title == "Follow up 1 of 3: Kiran Gems" and "First touch" in task.description
    await db.refresh(lead)
    assert lead.next_followup_at is None  # rescheduled only when the follow-up is actually sent

    await outreach.record_sent(lead.id, "whatsapp", "Follow-up 1")
    await db.refresh(lead)
    assert lead.followup_step == 2 and timedelta(hours=47) < lead.next_followup_at - utcnow() <= timedelta(hours=48)

    for step in (3, 4):  # after the 3rd follow-up there are no more
        await outreach.record_sent(lead.id, "whatsapp", f"Follow-up {step - 1}")
    await db.refresh(lead)
    assert lead.followup_step == 4 and lead.next_followup_at is None


async def test_followups_off_and_custom_delays(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    r = await client.put("/api/leads/followups", json={"enabled": True, "delays_hours": [2, 72]}, headers=ORIGIN)
    assert r.json()["delays_hours"] == [2, 72]
    lead = await _lead(db)
    await outreach.record_sent(lead.id, "whatsapp", "Hi")
    await db.refresh(lead)
    assert timedelta(hours=1, minutes=59) < lead.next_followup_at - utcnow() <= timedelta(hours=2)
    assert (await client.post(f"/api/leads/{lead.id}/followups/stop", headers=ORIGIN)).json()["next_followup_at"] is None
    await client.put("/api/leads/followups", json={"enabled": False, "delays_hours": [24]}, headers=ORIGIN)
    other = await _lead(db, company="Shree Textiles", phone="+91 90000 00000")
    await outreach.record_sent(other.id, "whatsapp", "Hi")
    await db.refresh(other)
    assert other.next_followup_at is None


async def test_approved_whatsapp_is_logged_and_schedules_followup(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    real = httpx.AsyncClient
    monkeypatch.setattr(outreach_tool.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(200)), **kw))
    monkeypatch.setattr(get_settings(), "whatsapp_webhook_url", "https://wa.example.com/send")
    lead = await _lead(db)
    writer = await _agent(db, "Sales Writer")
    approval = Approval(agent_id=writer.id, action_type="send_whatsapp", payload_json={"to": lead.phone, "message": "Namaste!", "lead_id": lead.id},
                        preview="WhatsApp")  # fmt: skip
    db.add(approval)
    await db.commit()
    await login(client, admin.email)
    assert (await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)).json()["status"] == "executed"
    msg = (await db.execute(select(LeadMessage))).scalars().one()
    assert msg.direction == "out" and msg.body == "Namaste!" and msg.approval_id == approval.id
    await db.refresh(lead)
    assert lead.status == LeadStatus.contacted and lead.next_followup_at is not None


async def test_cloud_api_uses_template_outside_24h_window(company: None, db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.read()))
        if sent[-1]["type"] == "text" and len(sent) == 3:
            return httpx.Response(400, json={"error": {"code": 131047, "message": "Re-engagement message"}})
        return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(outreach_tool.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    s = get_settings()
    monkeypatch.setattr(s, "whatsapp_cloud_token", "cloud")
    monkeypatch.setattr(s, "whatsapp_phone_number_id", "123")
    monkeypatch.setattr(s, "whatsapp_template_name", "followup_v1")
    lead = await _lead(db, phone="98250 11111")
    ctx = ToolContext(agent_id=1)
    await outreach_tool._whatsapp(ctx, WhatsAppInput(to="98250 11111", message="Hello\nthere", lead_id=lead.id))
    assert sent[0]["type"] == "template" and sent[0]["to"] == "919825011111"
    assert sent[0]["template"]["components"][0]["parameters"][0]["text"] == "Hello there"

    lead.last_inbound_at = utcnow() - timedelta(hours=2)  # they wrote recently: free text is allowed
    await db.commit()
    await outreach_tool._whatsapp(ctx, WhatsAppInput(to="98250 11111", message="Sure!", lead_id=lead.id))
    assert sent[1]["type"] == "text" and sent[1]["text"]["body"] == "Sure!"

    monkeypatch.setattr(s, "whatsapp_template_name", "")
    lead.last_inbound_at = None
    await db.commit()
    with pytest.raises(outreach_tool.ToolError, match="24 hours"):
        await outreach_tool._whatsapp(ctx, WhatsAppInput(to="98250 11111", message="Hi again", lead_id=lead.id))


# --- routines --------------------------------------------------------------------------------------------------------


async def test_routines_cron_webhook_and_history(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    hunter = await _agent(db, "Lead Hunter")
    bad = await client.post("/api/routines", json={"name": "Weekly scan", "instruction": "Find 10 new jewellers.", "agent_id": hunter.id,
                                                   "cron": "not a cron"}, headers=ORIGIN)  # fmt: skip
    assert bad.status_code == 400
    r = (await client.post("/api/routines", json={"name": "Weekly scan", "instruction": "Find 10 new jewellers in Surat.", "agent_id": hunter.id,
                                                  "cron": "15 9 * * 1", "webhook": True}, headers=ORIGIN)).json()  # fmt: skip
    assert r["webhook_path"].startswith("/api/routines/hooks/") and r["agent_name"] == "Lead Hunter"

    await scheduler.tick(at(9, 15))  # Monday 09:15
    task = (await db.execute(select(Task).where(Task.routine_id == r["id"]))).scalars().one()
    assert task.assignee_agent_id == hunter.id and task.title.startswith("Weekly scan (") and "Find 10 new jewellers" in task.description
    assert task.created_by == f"routine:{r['id']}"

    assert (await client.post(f"/api/routines/{r['id']}/run", headers=ORIGIN)).status_code == 409  # previous run still open
    hook = (await client.post(r["webhook_path"], json={"city": "Rajkot"})).json()
    assert hook["skipped"] is True

    task.status = task.status.__class__.done
    await db.commit()
    hook = (await client.post(r["webhook_path"], json={"city": "Rajkot"})).json()
    hooked = await db.get(Task, hook["task_id"])
    assert '"city": "Rajkot"' in hooked.description

    runs = (await client.get(f"/api/routines/{r['id']}/runs")).json()
    assert [x["id"] for x in runs] == [hooked.id, task.id]
    listing = (await client.get("/api/routines")).json()[0]
    assert listing["runs"] == 2 and listing["last_task_id"] == hooked.id

    await client.patch(f"/api/routines/{r['id']}", json={"enabled": False}, headers=ORIGIN)
    assert (await client.post(r["webhook_path"], json={})).status_code == 409
    assert (await client.post("/api/routines/hooks/wrong-token", json={})).status_code == 404
    await client.patch(f"/api/routines/{r['id']}", json={"webhook": False}, headers=ORIGIN)
    assert (await client.post(r["webhook_path"], json={})).status_code == 404
    await client.delete(f"/api/routines/{r['id']}", headers=ORIGIN)
    await db.refresh(hooked)
    assert hooked.routine_id is None  # history stays on the board
    assert (await db.execute(select(Routine))).first() is None


# --- Telegram --------------------------------------------------------------------------------------------------------


@pytest.fixture()
def tg(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        return {"username": "la_hq_bot"} if method == "getMe" else True

    monkeypatch.setattr(get_settings(), "telegram_bot_token", "123:abc")
    monkeypatch.setattr(telegram, "call", fake_call)
    monkeypatch.setattr(telegram, "_bot_username", None)
    return calls


def _msg(chat_id: int, text_: str) -> dict[str, Any]:
    return {"message": {"chat": {"id": chat_id, "type": "private"}, "from": {"username": "founder"}, "text": text_}}


async def test_telegram_link_approvals_and_chat(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User, staff: User,
                                                llm: FakeAnthropic, tg: list[tuple[str, dict[str, Any]]]) -> None:  # fmt: skip
    await login(client, admin.email)
    link = (await client.post("/api/telegram/link", headers=ORIGIN)).json()
    assert link["url"].startswith("https://t.me/la_hq_bot?start=")
    code = link["url"].split("start=")[1]
    tampered = code[:-1] + ("y" if code.endswith("x") else "x")  # always a different last character
    assert telegram.check_code(code) == admin.id and telegram.check_code(tampered) is None
    assert telegram.check_code(telegram.link_code(staff.id)) == staff.id

    await telegram.handle_update(_msg(555, "hello"))
    assert "isn't connected" in tg[-1][1]["text"]
    await telegram.handle_update(_msg(777, f"/start {telegram.link_code(staff.id)}"))
    assert "Only an active admin" in tg[-1][1]["text"]
    await telegram.handle_update(_msg(555, f"/start {code}"))
    assert "Connected" in tg[-1][1]["text"]
    assert (await db.execute(select(TelegramLink))).scalars().one().chat_id == 555
    assert (await client.get("/api/telegram")).json()["linked"] is True

    # New approvals arrive with buttons; pressing Approve performs the action.
    writer = await _agent(db, "Sales Writer")
    approval = Approval(agent_id=writer.id, action_type="send_whatsapp", payload_json={"to": "+91 98250 11111", "message": "Hi"},
                        preview="WhatsApp to +91 98250 11111:\n\nHi")  # fmt: skip
    db.add(approval)
    await db.commit()
    await telegram.on_event({"type": "approval_created", "approval_id": approval.id, "agent": "Sales Writer", "preview": approval.preview})
    method, params = tg[-1]
    assert method == "sendMessage" and params["chat_id"] == 555 and "Sales Writer asks for approval" in params["text"]
    assert params["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"ap:{approval.id}:ok"

    await telegram.handle_update({"callback_query": {"id": "cb1", "data": f"ap:{approval.id}:ok",
                                                     "message": {"chat": {"id": 555}, "message_id": 9, "text": "…"}}})  # fmt: skip
    await db.refresh(approval)
    assert approval.status == ApprovalStatus.executed and approval.decided_by == admin.id  # WhatsApp not connected: noted, not sent
    assert any(m == "answerCallbackQuery" and "Approved" in p["text"] for m, p in tg)
    await telegram.handle_update({"callback_query": {"id": "cb2", "data": f"ap:{approval.id}:no", "message": {"chat": {"id": 999}}}})
    assert tg[-1][1]["text"] == "Not allowed."  # an unlinked chat can't decide

    # Alerts and agent reports are forwarded.
    await telegram.on_event({"type": "alert", "level": "critical", "title": "Claude plan limit reached", "body": "Resets 18:00"})
    assert tg[-1][1]["text"].startswith("🛑 Claude plan limit reached")
    await telegram.on_event({"type": "board_post", "agent": "Chief", "text": "## Daily brief\n**3** leads"})
    assert tg[-1][1]["text"] == "📋 Chief:\n\nDaily brief\n3 leads"

    # Typing a message = chatting with the Chief.
    llm.script_for("Chief", reply(text("All quiet today. **2** tasks in review.")))
    await telegram.handle_update(_msg(555, "Any news?"))
    await queue.wait_idle()
    for t in list(telegram._chat_tasks):
        await t
    assert tg[-1][1]["text"] == "All quiet today. 2 tasks in review."
    conv = (await db.execute(select(Conversation).where(Conversation.title == "Telegram chat"))).scalars().one()
    assert conv.user_id == admin.id

    await telegram.handle_update(_msg(555, "/stop"))
    assert (await db.execute(select(TelegramLink))).first() is None
