"""Phase 4: heartbeats (skip when idle), duties, the external-action approval gate, kill switch, live events, users."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, Approval, ApprovalStatus, Company, InboxItem, InboxKind, Run, RunStatus, Task, TaskStatus, User
from app.runtime import events, queue, scheduler
from app.tools import external
from tests.conftest import PASSWORD, login
from tests.fakes import FakeAnthropic, last_user_text, reply, text, tool
from tests.test_chat import ORIGIN

IST = ZoneInfo("Asia/Kolkata")


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


def at(hour: int, minute: int = 0, weekday_date: str = "2026-10-12") -> datetime:  # 2026-10-12 is a Monday
    return datetime.fromisoformat(f"{weekday_date}T{hour:02d}:{minute:02d}:00").replace(tzinfo=IST)


# --- heartbeats ----------------------------------------------------------------------------------------------------


async def test_heartbeat_skips_idle_agents_without_any_llm_call(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    # 09:00 Monday: the Chief's heartbeat (every 2h 09-21) is due; nobody has work.
    queued = await scheduler.tick(at(9))
    await queue.wait_idle()
    assert queued == [] and llm.calls == []
    assert (await db.execute(select(Run))).first() is None  # idle = not even a run row


async def test_heartbeat_wakes_agent_with_work(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    chief = await _agent(db, "Chief")
    db.add(InboxItem(agent_id=chief.id, kind=InboxKind.message, body="The Board asked for a status update."))
    await db.commit()
    llm.script_for("Chief", reply(text("Status: all quiet.")))
    queued = await scheduler.tick(at(9))
    await queue.wait_idle()
    assert len(queued) == 1
    run = await db.get(Run, queued[0])
    await db.refresh(run)
    assert run.trigger == "heartbeat" and run.status == RunStatus.succeeded
    assert "The Board asked for a status update." in last_user_text(llm.calls_for("Chief")[0])
    # Nothing is due at 10:30 -> nothing.
    assert await scheduler.tick(at(10, 30)) == []


async def test_heartbeat_picks_up_open_task(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    hunter = await _agent(db, "Lead Hunter")
    hunter.duties = []  # only the heartbeat at 07:00 remains
    db.add(Task(title="Find 5 clinics in Surat", created_by="user:1", assignee_agent_id=hunter.id, status=TaskStatus.todo))
    await db.commit()
    llm.script_for("Lead Hunter", reply(text("Found them.")))
    queued = await scheduler.tick(at(7))
    await queue.wait_idle()
    assert len(queued) == 1
    assert "Task #1: Find 5 clinics in Surat" in last_user_text(llm.calls_for("Lead Hunter")[0])


async def test_due_duty_runs_with_its_instruction(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    llm.script_for("Lead Hunter", reply(text("Saved 18 leads.")))
    queued = await scheduler.tick(at(7))
    await queue.wait_idle()
    runs = [await db.get(Run, rid) for rid in queued]
    assert [(r.trigger, r.note.split(":")[0]) for r in runs] == [("duty", "Morning lead hunt")]
    prompt = last_user_text(llm.calls_for("Lead Hunter")[0])
    assert prompt.startswith("Scheduled duty:") and "15–25 new ICP-fit businesses" in prompt
    # Content Marketer's Mon/Wed/Fri duty is due at 10:00 on Monday, not on Tuesday.
    assert len(await scheduler.tick(at(10))) == 1
    await queue.wait_idle()
    assert await scheduler.tick(at(10, weekday_date="2026-10-13")) == []


async def test_kill_switch_stops_scheduler_and_queued_runs(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    c = (await db.execute(select(Company))).scalars().one()
    c.paused = True
    await db.commit()
    assert await scheduler.tick(at(7)) == []
    hunter = await _agent(db, "Lead Hunter")
    run_id = await queue.enqueue_run(hunter.id, "duty", note="x")
    await queue.wait_idle()
    run = await db.get(Run, run_id)
    await db.refresh(run)
    assert run.status == RunStatus.skipped and llm.calls == []


# --- external actions need approval --------------------------------------------------------------------------------


async def _content_marketer_posts(db: AsyncSession, llm: FakeAnthropic, post: str) -> Approval:
    llm.script_for("Content Marketer", reply(tool("post_linkedin", {"text": post})), reply(text("Submitted for approval.")))
    await queue.enqueue_run((await _agent(db, "Content Marketer")).id, "duty", note="Social post: write one")
    await queue.wait_idle()
    return (await db.execute(select(Approval))).scalars().one()


async def test_external_action_waits_for_approval_then_runs(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                           llm: FakeAnthropic, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    sent: list[dict[str, Any]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append({"url": str(request.url), "json": request.read().decode()})
        return httpx.Response(200, json={"ok": True})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(external.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(external.get_settings(), "linkedin_webhook_url", "https://hooks.example.com/linkedin")

    approval = await _content_marketer_posts(db, llm, "We automated order intake for a Surat textile mill.")
    assert approval.status == ApprovalStatus.pending and approval.action_type == "post_linkedin"
    assert sent == []  # nothing left the building
    result = llm.calls_for("Content Marketer")[1]["messages"][-1]["content"][0]
    assert not result["is_error"] and "Nothing has been sent yet" in result["content"]

    await login(client, admin.email)
    assert (await client.get("/api/approvals/summary")).json()["actions"] == 1
    listed = (await client.get("/api/approvals?status=pending")).json()
    assert listed[0]["preview"].startswith("LinkedIn post:") and listed[0]["agent_name"] == "Content Marketer"

    llm.script_for("Content Marketer", reply(text("Noted, it's live.")))
    r = await client.post(f"/api/approvals/{approval.id}/approve",
                          json={"edits": {"text": "We automated order intake for a Surat textile mill — 6 h/day saved."}}, headers=ORIGIN)  # fmt: skip
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "executed" and body["result"] == "Posted to LinkedIn via the webhook."
    assert len(sent) == 1 and "6 h/day saved" in sent[0]["json"]
    await queue.wait_idle()
    notice = (await db.execute(select(InboxItem).where(InboxItem.kind == InboxKind.approval_result))).scalars().one()
    assert "was approved and done" in notice.body
    # Can't decide twice.
    assert (await client.post(f"/api/approvals/{approval.id}/reject", json={}, headers=ORIGIN)).status_code == 400


async def test_rejected_action_is_never_performed(client: httpx.AsyncClient, admin: User, staff: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    approval = await _content_marketer_posts(db, llm, "Hot take")
    await login(client, staff.email)
    assert (await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)).status_code == 403
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, admin.email)
    r = await client.post(f"/api/approvals/{approval.id}/reject", json={"comment": "Off-brand"}, headers=ORIGIN)
    assert r.json()["status"] == "rejected" and r.json()["result"] == ""
    await queue.wait_idle()
    notice = (await db.execute(select(InboxItem).where(InboxItem.kind == InboxKind.approval_result))).scalars().one()
    assert "rejected" in notice.body and "Off-brand" in notice.body


async def test_http_request_respects_allowlist(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    tech = await _agent(db, "Tech Lead")
    tech.tools = [*tech.tools, "http_request"]
    await db.commit()
    call = {"method": "POST", "url": "https://api.crm.example.com/leads", "json_body": {"name": "Kiran Gems"}, "purpose": "Sync a lead"}
    db.add(Task(title="Sync", created_by="user:1", assignee_agent_id=tech.id, status=TaskStatus.todo))
    await db.commit()
    llm.script_for("Tech Lead", reply(tool("http_request", call)), reply(text("Not allowed.")))
    await queue.enqueue_run(tech.id, "manual")
    await queue.wait_idle()
    refused = llm.calls_for("Tech Lead")[1]["messages"][-1]["content"][0]
    assert refused["is_error"] and "isn't on the HTTP allowlist" in refused["content"]
    assert (await db.execute(select(Approval))).first() is None

    await login(client, admin.email)
    r = await client.patch("/api/company", json={"http_allowlist": ["https://crm.example.com/", "bad domain"]}, headers=ORIGIN)
    assert r.status_code == 400
    r = await client.patch("/api/company", json={"http_allowlist": ["crm.example.com"]}, headers=ORIGIN)
    assert r.json()["http_allowlist"] == ["crm.example.com"]
    db.add(Task(title="Sync again", created_by="user:1", assignee_agent_id=tech.id, status=TaskStatus.todo))
    await db.commit()
    llm.script_for("Tech Lead", reply(tool("http_request", call)), reply(text("Filed.")))
    await queue.enqueue_run(tech.id, "manual")
    await queue.wait_idle()
    approval = (await db.execute(select(Approval))).scalars().one()
    assert approval.preview.startswith("POST https://api.crm.example.com/leads")


# --- live activity -------------------------------------------------------------------------------------------------


async def test_runs_publish_live_events(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    hunter = await _agent(db, "Lead Hunter")
    llm.script_for("Lead Hunter", reply(tool("task_list", {"scope": "mine"})), reply(text("Nothing open.")))
    async with events.subscribe() as q:
        await queue.enqueue_run(hunter.id, "duty", note="Morning lead hunt: go")
        await queue.wait_idle()
        got: list[dict[str, Any]] = []
        while not q.empty():
            got.append(q.get_nowait())
    kinds = [e["type"] for e in got]
    assert kinds[0] == "run_started" and kinds[-1] == "run_finished" and "run_step" in kinds
    step = next(e for e in got if e["type"] == "run_step" and e["status"] == "done")
    assert step["agent"] == "Lead Hunter" and step["summary"] == "Checked the task list" and "output" in step


async def test_activity_stream_requires_login(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/activity/stream")).status_code == 401


async def test_working_flag_inbox_and_run_now(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    hunter = await _agent(db, "Lead Hunter")
    db.add(InboxItem(agent_id=hunter.id, kind=InboxKind.message, body="Ping"))
    await db.commit()
    agents = {a["name"]: a for a in (await client.get("/api/agents")).json()}
    assert agents["Lead Hunter"]["unread_inbox"] == 1 and agents["Lead Hunter"]["working"] is False
    llm.script_for("Lead Hunter", reply(text("Pong")))
    r = await client.post(f"/api/agents/{hunter.id}/run", headers=ORIGIN)
    assert r.status_code == 202 and r.json()["queued"]
    await queue.wait_idle()
    inbox = (await client.get(f"/api/agents/{hunter.id}/inbox")).json()
    assert inbox[0]["body"] == "Ping" and inbox[0]["read"] is True


# --- users ----------------------------------------------------------------------------------------------------------


async def test_user_management(client: httpx.AsyncClient, admin: User, staff: User) -> None:
    await login(client, staff.email)
    assert (await client.get("/api/users")).status_code == 403
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, admin.email)
    r = await client.post("/api/users", json={"name": "Ops", "email": "ops@example.com", "password": "long-password-1"}, headers=ORIGIN)
    assert r.status_code == 201 and r.json()["role"] == "staff"
    await client.post("/api/users", json={"name": "Dev", "email": "dev@example.com", "password": "long-password-2"}, headers=ORIGIN)
    r = await client.post("/api/users", json={"name": "Five", "email": "five@example.com", "password": "long-password-3"}, headers=ORIGIN)
    assert r.status_code == 400 and "MAX_USERS" in r.json()["detail"]
    assert (await client.patch(f"/api/users/{admin.id}", json={"active": False}, headers=ORIGIN)).status_code == 400

    # Deactivating signs the user out everywhere.
    other = httpx.AsyncClient(transport=client._transport, base_url="http://testserver")  # noqa: SLF001
    async with other:
        await other.post("/api/auth/login", json={"email": staff.email, "password": PASSWORD})
        assert (await other.get("/api/auth/me")).status_code == 200
        assert (await client.patch(f"/api/users/{staff.id}", json={"active": False}, headers=ORIGIN)).json()["active"] is False
        assert (await other.get("/api/auth/me")).status_code == 401


async def test_system_info_has_no_secrets(client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    info = (await client.get("/api/company/system")).json()
    assert info["limits"]["max_tool_steps"] == 25 and info["models"]["chief"] == "claude-opus-5-5"
    assert "test-key" not in str(info) and "secret" not in str(info).lower()
