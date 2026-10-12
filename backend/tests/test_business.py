"""Phase 6: leads (dedupe, tools, CSV), outreach via approvals (WhatsApp webhook, SMTP), daily Board brief, proposal docx."""

from __future__ import annotations

import io
from datetime import datetime
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo

import docx
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Agent, Approval, ApprovalStatus, Conversation, Deliverable, Lead, LeadStatus, Message, User
from app.runtime import queue, scheduler
from app.services.leads import name_key, normalize_phone, normalize_website
from app.tools import outreach
from tests.conftest import login
from tests.fakes import FakeAnthropic, is_tool_result_turn, last_user_text, reply, text, tool
from tests.test_chat import ORIGIN

IST = ZoneInfo("Asia/Kolkata")
MONDAY = "2026-10-12"

KIRAN = {"company": "Kiran Gems Pvt Ltd", "industry": "Diamond", "city": "Surat", "website": "https://www.kirangems.com/about",
         "phone": "+91 98250 11111", "fit_score": 8, "fit_reason": "High enquiry volume on WhatsApp"}  # fmt: skip


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


def at(hour: int, minute: int = 0) -> datetime:
    return datetime.fromisoformat(f"{MONDAY}T{hour:02d}:{minute:02d}:00").replace(tzinfo=IST)


# --- normalisation (ported from la-agent-office) ------------------------------------------------------------------


def test_normalizers() -> None:
    assert normalize_website("https://www.Foo.com/x?y=1") == "foo.com"
    assert normalize_website(None) is None
    assert normalize_phone("+91 98250-12345") == "9825012345"
    assert normalize_phone("098250 12345") == "9825012345"
    assert name_key("Kiran Gems Pvt. Ltd.", "Surat") == name_key("kiran gems", "SURAT")


# --- leads -----------------------------------------------------------------------------------------------------------


async def test_lead_hunter_morning_duty_saves_deduplicated_leads(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    llm.script_for("Lead Hunter",
        reply(tool("leads_query", {"city": "Surat"}),
              tool("leads_upsert", {"leads": [KIRAN, {"company": "Shree Packaging", "industry": "Packaging", "city": "Vapi",
                                                     "email": "info@shreepack.in", "fit_score": 6}]})),
        reply(text("Saved 2 leads.")),
    )  # fmt: skip
    queued = await scheduler.tick(at(7))
    await queue.wait_idle()
    assert len(queued) == 1  # the 07:00 duty
    assert "15–25 new ICP-fit businesses" in last_user_text(llm.calls_for("Lead Hunter")[0])
    leads = (await db.execute(select(Lead).order_by(Lead.id))).scalars().all()
    hunter = await _agent(db, "Lead Hunter")
    assert [(lead.company, lead.website_key, lead.phone_key, lead.created_by) for lead in leads] == [
        ("Kiran Gems Pvt Ltd", "kirangems.com", "9825011111", f"agent:{hunter.id}"),
        ("Shree Packaging", None, None, f"agent:{hunter.id}"),
    ]

    # Next morning the same businesses come back in another shape: no duplicates, empty fields filled.
    llm.script_for("Lead Hunter", reply(tool("leads_upsert", {"leads": [
        {"company": "KIRAN GEMS", "city": "Surat", "website": "kirangems.com", "email": "info@kirangems.com"},
        {"company": "Shree Packaging Ltd", "city": "Vapi"},
    ]})), reply(text("ok")))  # fmt: skip
    await queue.enqueue_run(hunter.id, "duty", note="Morning lead hunt: again")
    await queue.wait_idle()
    result = llm.calls_for("Lead Hunter")[-1]["messages"][-1]["content"][0]["content"]
    assert "0 new" in result and "1 updated" in result and "already known" in result
    kiran = (await db.execute(select(Lead).where(Lead.website_key == "kirangems.com"))).scalars().one()
    await db.refresh(kiran)  # this session cached it before the agent's update
    assert kiran.email == "info@kirangems.com" and kiran.company == "Kiran Gems Pvt Ltd"
    assert len((await db.execute(select(Lead))).scalars().all()) == 2


async def test_csv_import_export_and_edit(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    csv_text = ("Company Name,Sector,Location,Web,Mobile,Score,Whatever\n"
                "Kiran Gems,Diamond,Surat,kirangems.com,9825011111,8,x\n"
                "Kiran Gems,Diamond,Surat,https://kirangems.com,,,\n"
                "City Hospital,Healthcare,Surat,,0261 2345678,7,\n")  # fmt: skip
    r = await client.post("/api/leads/import", files={"file": ("leads.csv", csv_text.encode(), "text/csv")}, headers=ORIGIN)
    body = r.json()
    assert (body["rows"], body["created"], body["unknown_columns"]) == (3, 2, ["Whatever"])
    listed = (await client.get("/api/leads?city=Surat")).json()
    assert [x["company"] for x in listed["leads"]] == ["Kiran Gems", "City Hospital"] and listed["counts"]["new"] == 2
    assert listed["industries"] == ["Diamond", "Healthcare"]

    kiran = listed["leads"][0]
    r = await client.patch(f"/api/leads/{kiran['id']}", json={"status": "contacted", "notes": "Called, interested."}, headers=ORIGIN)
    assert r.json()["status"] == "contacted" and r.json()["last_contacted_at"]
    # A manual duplicate is refused.
    assert (await client.post("/api/leads", json={"company": "Kiran", "website": "http://kirangems.com"}, headers=ORIGIN)).status_code == 409

    export = await client.get("/api/leads/export.csv?status=contacted")
    lines = export.text.strip().splitlines()
    assert lines[0].startswith("id,company") and len(lines) == 2 and "Kiran Gems" in lines[1]


# --- outreach through approvals --------------------------------------------------------------------------------------


async def _sales_writer_drafts(db: AsyncSession, llm: FakeAnthropic, call: dict[str, Any], tool_name: str = "send_whatsapp") -> Approval:
    lead = Lead(company="Kiran Gems", city="Surat", phone="+91 98250 11111", email="info@kirangems.com", name_key="k|s")
    db.add(lead)
    await db.commit()
    llm.script_for("Sales Writer", reply(tool(tool_name, {**call, "lead_id": lead.id})), reply(text("Drafted.")))
    await queue.enqueue_run((await _agent(db, "Sales Writer")).id, "duty", note="Daily follow-ups: go")
    await queue.wait_idle()
    await db.refresh(lead)
    assert lead.status == LeadStatus.drafted  # the draft waits for the Board
    return (await db.execute(select(Approval))).scalars().one()


async def test_whatsapp_draft_waits_then_sends_via_webhook(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                           llm: FakeAnthropic, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    sent: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"queued": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(outreach.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(get_settings(), "whatsapp_webhook_url", "https://wa.example.com/send")
    monkeypatch.setattr(get_settings(), "whatsapp_webhook_token", "tok-123")

    approval = await _sales_writer_drafts(db, llm, {"to": "+91 98250 11111", "message": "Namaste! Saw your diamond catalogue…"})
    assert approval.status == ApprovalStatus.pending and approval.preview.startswith("WhatsApp to +91 98250 11111 (lead #")
    assert sent == []

    await login(client, admin.email)
    r = await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)
    assert r.json()["status"] == "executed"
    assert len(sent) == 1 and sent[0].headers["authorization"] == "Bearer tok-123"
    assert b"Namaste" in sent[0].read()
    lead = (await db.execute(select(Lead))).scalars().one()
    await db.refresh(lead)
    assert lead.status == LeadStatus.contacted and lead.last_contacted_at is not None


async def test_whatsapp_without_webhook_is_not_sent(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    approval = await _sales_writer_drafts(db, llm, {"to": "+91 98250 11111", "message": "Hello"})
    await login(client, admin.email)
    r = await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)
    assert "NOT sent" in r.json()["result"]
    lead = (await db.execute(select(Lead))).scalars().one()
    await db.refresh(lead)
    assert lead.status == LeadStatus.drafted


async def test_email_goes_through_smtp_after_approval(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                      llm: FakeAnthropic, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    outbox: list[EmailMessage] = []
    monkeypatch.setattr(outreach, "_smtp_send", outbox.append)
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.com")
    monkeypatch.setattr(get_settings(), "smtp_from", "hello@letsautomation.in")
    approval = await _sales_writer_drafts(db, llm, {"to": "info@kirangems.com", "subject": "WhatsApp ordering", "body": "Hi team…"}, "send_email")
    await login(client, admin.email)
    r = await client.post(f"/api/approvals/{approval.id}/approve", json={"edits": {"subject": "Faster WhatsApp ordering"}}, headers=ORIGIN)
    assert r.json()["status"] == "executed"
    assert outbox[0]["Subject"] == "Faster WhatsApp ordering" and outbox[0]["From"] == "hello@letsautomation.in"


async def test_bad_phone_is_refused_before_approval(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    llm.script_for("Sales Writer", reply(tool("send_whatsapp", {"to": "12345", "message": "hi"})), reply(text("Oops.")))
    await queue.enqueue_run((await _agent(db, "Sales Writer")).id, "duty", note="x")
    await queue.wait_idle()
    result = llm.calls_for("Sales Writer")[1]["messages"][-1]["content"][0]
    assert result["is_error"] and "phone number" in result["content"]
    assert (await db.execute(select(Approval))).first() is None


# --- daily Board brief --------------------------------------------------------------------------------------------------


async def test_daily_board_brief_arrives_in_chat(company: None, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    db.add(Lead(company="Kiran Gems", city="Surat", name_key="k|s", created_by="agent:3"))
    await db.commit()
    seen: dict[str, str] = {}

    def chief(kw: dict[str, Any]) -> dict[str, Any]:
        if not is_tool_result_turn(kw):
            return reply(tool("company_report", {"period": "today"}))
        content = kw["messages"][-1]["content"][0]["content"]
        if "Operations report" in content:
            seen["report"] = content
            return reply(tool("report_to_board", {"message": "**Today:** 1 new lead (Kiran Gems). Nothing blocked."}))
        return reply(text("Brief posted."))

    llm.respond_as("Chief", chief)
    queued = await scheduler.tick(at(21))
    await queue.wait_idle()
    assert len(queued) == 1
    assert "Daily Board brief" in last_user_text(llm.calls_for("Chief")[0])
    assert "New leads: 1 (Lead Hunter: 1)" in seen["report"] and "month to date" in seen["report"]
    conv = (await db.execute(select(Conversation).where(Conversation.user_id == admin.id))).scalars().one()
    assert conv.title == "Updates from Chief"
    msg = (await db.execute(select(Message).where(Message.conversation_id == conv.id))).scalars().one()
    assert msg.content.startswith("**Today:** 1 new lead")


# --- branded proposal -----------------------------------------------------------------------------------------------------


async def test_proposal_download_has_letterhead(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    db.add(Deliverable(title="Proposal: WhatsApp ordering bot", kind="markdown",
                       content="# Proposal\n\n## Investment\n\n| Item | Price |\n|---|---|\n| Setup | Rs 40,000 |"))  # fmt: skip
    await db.commit()
    r = await client.get("/api/deliverables/1/download?format=proposal")
    assert r.status_code == 200 and 'filename="Proposal_ WhatsApp ordering bot.docx"' in r.headers["content-disposition"]
    d = docx.Document(io.BytesIO(r.content))
    assert d.sections[0].header.paragraphs[0].text.startswith("Lets Automation")
    assert d.paragraphs[0].text == "Proposal: WhatsApp ordering bot" and d.tables[0].cell(1, 1).text == "Rs 40,000"
