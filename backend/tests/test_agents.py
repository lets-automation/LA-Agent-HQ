"""Phase 2: agents CRUD + rules, hiring flow through the Chief, approvals, chatting with any agent."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Agent, AgentStatus, HireRequest, HireStatus, InboxItem, InboxKind, User
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text, tool
from tests.test_chat import ORIGIN, sse_events

HIRE = {
    "name": "Competitor Watcher",
    "title": "Competitive Intelligence Analyst",
    "role_description": "Tracks competing AI agencies in Gujarat.",
    "system_prompt": "You track competitor AI agencies in Gujarat. Every week report new offerings, pricing and clients with sources.",
    "model": "worker",
    "tools": ["web_search", "web_fetch"],
    "heartbeat_cron": "0 8 * * 1",
    "monthly_budget_usd": 8,
    "reason": "Nobody tracks competitors today.",
}


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def _chat(client: httpx.AsyncClient, content: str, agent_id: int | None = None) -> list[dict[str, Any]]:
    conv = (await client.post("/api/conversations", json={"agent_id": agent_id}, headers=ORIGIN)).json()
    r = await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": content}, headers=ORIGIN)
    assert r.status_code == 200, r.text
    return sse_events(r.text)


async def test_chief_proposes_hire_board_approves_agent_joins(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    llm.script(
        reply(text("We need a specialist for that."), tool("hire_agent", HIRE)),
        reply(text("I've proposed hiring a Competitor Watcher — approve it below.")),
    )
    events = await _chat(client, "we need someone to track competitor AI agencies in Gujarat")

    # The hire tool was offered to the Chief and its result went back to the model.
    assert "hire_agent" in {t["name"] for t in llm.calls[0]["tools"]}
    result = llm.calls[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and not result["is_error"] and "waits for the Board" in result["content"]

    card = next(e for e in events if e["type"] == "card")["card"]
    assert card["kind"] == "hire"
    done = next(e for e in events if e["type"] == "done")["message"]
    assert done["cards"] == [card]
    assert any(s["summary"] == "Proposed hiring Competitor Watcher" for s in done["steps"])

    hire = (await client.get(f"/api/hires/{card['hire_id']}")).json()
    assert hire["status"] == "pending" and hire["proposed_by"] == "Chief" and hire["manager_name"] == "Chief"
    assert (await client.get("/api/approvals/summary")).json()["hires"] == 1
    assert not any(a["name"] == "Competitor Watcher" for a in (await client.get("/api/agents")).json())

    # Board approves with an edit.
    r = await client.post(f"/api/hires/{card['hire_id']}/approve", json={"edits": {"monthly_budget_usd": 5}, "comment": "Go"}, headers=ORIGIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    agents = {a["name"]: a for a in (await client.get("/api/agents")).json()}
    watcher = agents["Competitor Watcher"]
    assert watcher["manager_name"] == "Chief" and watcher["monthly_budget_usd"] == 5
    assert watcher["model"] == get_settings().model_worker and watcher["heartbeat_cron"] == "0 8 * * 1"
    assert watcher["id"] in agents["Chief"]["reports"]

    chief = await _agent(db, "Chief")
    inbox = {(i.agent_id, i.kind) for i in (await db.execute(select(InboxItem))).scalars()}
    assert (watcher["id"], InboxKind.message) in inbox  # onboarding
    assert (chief.id, InboxKind.approval_result) in inbox
    # Deciding twice is refused.
    again = await client.post(f"/api/hires/{card['hire_id']}/reject", json={}, headers=ORIGIN)
    assert again.status_code == 400


async def test_rejected_hire_tells_the_chief(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    llm.script(reply(tool("hire_agent", HIRE)), reply(text("Submitted.")))
    events = await _chat(client, "hire someone")
    hire_id = next(e for e in events if e["type"] == "card")["card"]["hire_id"]
    r = await client.post(f"/api/hires/{hire_id}/reject", json={"comment": "Not this quarter"}, headers=ORIGIN)
    assert r.json()["status"] == "rejected"
    item = (await db.execute(select(InboxItem).where(InboxItem.kind == InboxKind.approval_result))).scalars().one()
    assert "Not this quarter" in item.body
    assert (await db.execute(select(Agent).where(Agent.name == "Competitor Watcher"))).first() is None


async def test_staff_cannot_approve_hires(client: httpx.AsyncClient, staff: User, db: AsyncSession, company: None) -> None:
    db.add(HireRequest(spec_json={"name": "X"}, reason="r"))
    await db.commit()
    await login(client, staff.email)
    hire_id = (await client.get("/api/hires")).json()[0]["id"]
    assert (await client.post(f"/api/hires/{hire_id}/approve", json={}, headers=ORIGIN)).status_code == 403


async def test_auto_approve_hires(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic,
                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(get_settings(), "auto_approve_hires", True)
    await login(client, admin.email)
    llm.script(reply(tool("hire_agent", HIRE)), reply(text("Hired.")))
    await _chat(client, "hire someone")
    hire = (await db.execute(select(HireRequest))).scalars().one()
    assert hire.status == HireStatus.approved and hire.agent_id is not None


async def test_invalid_hire_returns_tool_error(client: httpx.AsyncClient, admin: User, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    llm.script(reply(tool("hire_agent", {**HIRE, "name": "Lead Hunter"})), reply(text("That name is taken.")))
    await _chat(client, "hire a lead hunter")
    result = llm.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] and "already an agent called Lead Hunter" in result["content"]


async def test_agent_limit_and_hierarchy_depth(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    await login(client, admin.email)
    chief = await _agent(db, "Chief")
    analyst = await _agent(db, "Research Analyst")  # depth 2 (Board > Chief > Analyst)
    base = {k: v for k, v in HIRE.items() if k != "reason"}
    # Level 3 under the analyst is fine, level 4 is not.
    r = await client.post("/api/agents", json={**base, "name": "Junior", "manager_id": analyst.id}, headers=ORIGIN)
    assert r.status_code == 201, r.text
    junior_id = r.json()["id"]
    r = await client.post("/api/agents", json={**base, "name": "Intern", "manager_id": junior_id}, headers=ORIGIN)
    assert r.status_code == 400 and "deeper than 3" in r.json()["detail"]
    # Moving the analyst (who now has a report) under another specialist would make it 4 deep.
    hunter = await _agent(db, "Lead Hunter")
    r = await client.patch(f"/api/agents/{analyst.id}", json={"manager_id": hunter.id}, headers=ORIGIN)
    assert r.status_code == 400
    # Cycles are refused.
    r = await client.patch(f"/api/agents/{chief.id}", json={"manager_id": analyst.id}, headers=ORIGIN)
    assert r.status_code == 400
    # Agent cap.
    monkeypatch.setattr(get_settings(), "max_agents", 8)
    r = await client.post("/api/agents", json={**base, "name": "One Too Many", "manager_id": chief.id}, headers=ORIGIN)
    assert r.status_code == 400 and "limit" in r.json()["detail"]


async def test_edit_pause_and_retire_agent(client: httpx.AsyncClient, admin: User, staff: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    analyst = await _agent(db, "Research Analyst")
    chief = await _agent(db, "Chief")
    r = await client.patch(f"/api/agents/{analyst.id}", json={"tools": ["web_search", "nope"]}, headers=ORIGIN)
    assert r.status_code == 400 and "Unknown tools: nope" in r.json()["detail"]
    r = await client.patch(f"/api/agents/{analyst.id}", json={"heartbeat_cron": "every morning"}, headers=ORIGIN)
    assert r.status_code == 400
    r = await client.patch(f"/api/agents/{analyst.id}", json={"status": "paused", "model": "cheap", "heartbeat_cron": ""}, headers=ORIGIN)
    body = r.json()
    assert body["status"] == "paused" and body["model"] == get_settings().model_cheap and body["heartbeat_cron"] is None
    assert (await client.patch(f"/api/agents/{chief.id}", json={"status": "terminated"}, headers=ORIGIN)).status_code == 400

    # Retiring a manager moves its reports up a level.
    base = {k: v for k, v in HIRE.items() if k != "reason"}
    junior = (await client.post("/api/agents", json={**base, "name": "Junior", "manager_id": analyst.id}, headers=ORIGIN)).json()
    await client.patch(f"/api/agents/{analyst.id}", json={"status": "terminated"}, headers=ORIGIN)
    assert (await client.get(f"/api/agents/{junior['id']}")).json()["manager_id"] == chief.id
    assert all(a["name"] != "Research Analyst" for a in (await client.get("/api/agents")).json())

    # Staff can view but not edit.
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, staff.email)
    assert (await client.get(f"/api/agents/{chief.id}")).json()["system_prompt"].startswith("You are the Chief")
    assert (await client.patch(f"/api/agents/{chief.id}", json={"title": "x"}, headers=ORIGIN)).status_code == 403


async def test_chat_directly_with_an_agent(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    hunter = await _agent(db, "Lead Hunter")
    llm.script(reply(text("I find leads.")))
    events = await _chat(client, "what do you do?", agent_id=hunter.id)
    assert next(e for e in events if e["type"] == "done")["message"]["content"] == "I find leads."
    assert "You are the Lead Hunter" in llm.calls[0]["system"][0]["text"]
    assert llm.calls[0]["model"] == hunter.model
    # The Lead Hunter can't hire.
    assert "hire_agent" not in {t["name"] for t in llm.calls[0].get("tools", [])}


async def test_tool_and_model_catalogs(client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    tools = {t["name"]: t for t in (await client.get("/api/tools")).json()}
    assert tools["hire_agent"]["side_effect"] == "write" and tools["web_search"]["side_effect"] == "read"
    tiers = [m["tier"] for m in (await client.get("/api/models")).json()]
    assert tiers == ["chief", "worker", "cheap"]


async def test_paused_agent_cannot_chat(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    hunter = await _agent(db, "Lead Hunter")
    hunter.status = AgentStatus.paused
    await db.commit()
    events = await _chat(client, "hi", agent_id=hunter.id)
    done = next(e for e in events if e["type"] == "done")["message"]
    assert done["status"] == "error" and "paused" in done["error"]
