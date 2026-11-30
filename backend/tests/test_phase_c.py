"""Phase C: connected apps over MCP (allow / ask / off), skills library, feedback → lessons, quality checks."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, AgentRevision, Approval, EvalCase, EvalRun, Feedback, Memory, Message, User
from app.runtime import queue
from app.runtime.executor import execute_tool
from app.services import mcp as mcp_svc
from app.tools.base import ToolContext
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def _chat(client: httpx.AsyncClient, content: str, agent_id: int | None = None) -> dict[str, Any]:
    conv = (await client.post("/api/conversations", json={"agent_id": agent_id} if agent_id else {}, headers=ORIGIN)).json()
    async with client.stream("POST", f"/api/conversations/{conv['id']}/messages", json={"content": content}, headers=ORIGIN) as r:
        async for _ in r.aiter_lines():
            pass
    await queue.wait_idle()
    return (await client.get(f"/api/conversations/{conv['id']}")).json()


# --- connected apps (MCP) --------------------------------------------------------------------------------------------


@pytest.fixture()
def demo_server() -> Any:
    srv = MCPServer("rates")
    invoices: list[dict[str, Any]] = []

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def lookup_rate(city: str) -> str:
        """Today's diamond polishing rate for a city."""
        return f"{city}: Rs 450 per carat"

    @srv.tool()
    def create_invoice(client_name: str, amount: int) -> str:
        """Create an invoice in the accounting app."""
        invoices.append({"client": client_name, "amount": amount})
        return f"Invoice #{len(invoices)} created for {client_name}"

    @srv.tool(annotations=ToolAnnotations(destructive_hint=True))
    def delete_everything() -> str:
        """Delete all records."""
        return "deleted"

    mcp_svc.TRANSPORT_OVERRIDE["rates"] = srv
    mcp_svc.invalidate()
    yield invoices
    mcp_svc.TRANSPORT_OVERRIDE.pop("rates", None)
    mcp_svc.invalidate()


async def test_mcp_connection_policies_and_agent_use(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                     llm: FakeAnthropic, demo_server: list[dict[str, Any]]) -> None:  # fmt: skip
    await login(client, admin.email)
    bad = await client.post("/api/mcp", json={"slug": "rates", "label": "Rates", "url": "https://rates.example.com/mcp",
                                              "headers": {"Authorization": "Bearer sk-live-123"}}, headers=ORIGIN)  # fmt: skip
    assert bad.status_code == 400 and "${" in bad.json()["detail"]  # secrets go in .env, not the app

    r = await client.post("/api/mcp", json={"slug": "rates", "label": "Rates", "url": "https://rates.example.com/mcp"}, headers=ORIGIN)
    server = r.json()
    policies = {t["name"]: t["policy"] for t in server["tools"]}
    assert policies == {"lookup_rate": "allow", "create_invoice": "ask", "delete_everything": "ask"} and server["last_error"] is None

    r = await client.put(f"/api/mcp/{server['id']}/policies", json={"policies": {"delete_everything": "off"}}, headers=ORIGIN)
    assert {t["name"]: t["policy"] for t in r.json()["tools"]}["delete_everything"] == "off"

    catalog = {t["name"]: t for t in (await client.get("/api/tools")).json()}
    assert catalog["mcp:rates"]["side_effect"] == "app"

    chief = await _agent(db, "Chief")
    hunter = await _agent(db, "Lead Hunter")
    r = await client.patch(f"/api/agents/{chief.id}", json={"tools": [*chief.tools, "mcp:rates"]}, headers=ORIGIN)
    assert r.status_code == 200, r.text

    # The agent sees the allowed + ask tools (not the one switched off).
    llm.script(reply(text("Checked.")))
    await _chat(client, "What's the rate in Surat?")
    offered = {t["name"] for t in llm.calls[0]["tools"]}
    assert {"mcp__rates__lookup_rate", "mcp__rates__create_invoice"} <= offered and "mcp__rates__delete_everything" not in offered

    ctx = ToolContext(agent_id=chief.id)
    out, is_error, _ = await execute_tool(ctx, "mcp__rates__lookup_rate", {"city": "Surat"})
    assert not is_error and out == "Surat: Rs 450 per carat"
    out, is_error, _ = await execute_tool(ctx, "mcp__rates__delete_everything", {})
    assert is_error and "turned off" in out
    out, is_error, _ = await execute_tool(ToolContext(agent_id=hunter.id), "mcp__rates__lookup_rate", {"city": "Surat"})
    assert is_error and "not allowed" in out
    out, is_error, _ = await execute_tool(ctx, "mcp__rates__lookup_rate", {})
    assert is_error and "reported an error" in out  # the server's own validation comes back to the agent

    # "ask" tools wait for the Board, then really run.
    out, is_error, _ = await execute_tool(ctx, "mcp__rates__create_invoice", {"client_name": "Kiran Gems", "amount": 49999})
    assert not is_error and "Submitted for the Board's approval" in out and demo_server == []
    approval = (await db.execute(select(Approval))).scalars().one()
    assert approval.action_type == "mcp__rates__create_invoice" and "Rates → create_invoice" in approval.preview
    r = (await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)).json()
    assert r["status"] == "executed" and demo_server == [{"client": "Kiran Gems", "amount": 49999}]
    assert "Invoice #1 created" in r["result"]

    # Removing the connection takes it away from every agent.
    assert (await client.delete(f"/api/mcp/{server['id']}", headers=ORIGIN)).status_code == 204
    await db.refresh(chief)
    assert "mcp:rates" not in chief.tools


async def test_mcp_connection_error_is_shown(company: None, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    r = (await client.post("/api/mcp", json={"slug": "broken", "label": "Broken", "transport": "stdio", "command": "definitely-not-a-command-xyz"},
                           headers=ORIGIN)).json()  # fmt: skip
    assert r["tools"] == [] and r["last_error"].startswith("Couldn't connect to Broken")
    assert (await client.post("/api/mcp", json={"slug": "Bad Slug", "label": "Bad", "url": "https://x.example.com"}, headers=ORIGIN)).status_code == 400


# --- skills ----------------------------------------------------------------------------------------------------------


async def test_skills_versions_attach_and_test(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    r = (await client.post("/api/skills", json={
        "name": "Gujarati follow-up", "description": "Short WhatsApp follow-ups in Gujarati",
        "instructions": "Write in simple Gujarati. Max 3 lines. End with one question.",
        "test_inputs": [{"name": "Jeweller", "input": "Follow up with Kiran Gems about order automation."}, {"name": "", "input": ""}],
    }, headers=ORIGIN)).json()  # fmt: skip
    sid = r["id"]
    assert r["version"] == 1 and r["test_inputs"] == [{"name": "Jeweller", "input": "Follow up with Kiran Gems about order automation."}]

    writer = await _agent(db, "Sales Writer")
    r = (await client.put(f"/api/skills/{sid}/agents", json={"agent_ids": [writer.id]}, headers=ORIGIN)).json()
    assert r["agents"] == [{"id": writer.id, "name": "Sales Writer"}]
    await db.refresh(writer)
    assert writer.skills == [sid]
    rev = (await db.execute(select(AgentRevision).where(AgentRevision.agent_id == writer.id).order_by(AgentRevision.version.desc()))).scalars().first()
    assert rev.reason == "Added skill Gujarati follow-up" and rev.changes["skills"] == {"old": [], "new": [sid]}

    # The skill is in the agent's context on every run.
    llm.script_for("Sales Writer", reply(text("Done.")))
    await _chat(client, "Draft a follow-up", agent_id=writer.id)
    system = json.dumps(llm.calls_for("Sales Writer")[0]["system"], ensure_ascii=False)
    assert "## Skill: Gujarati follow-up" in system and "End with one question." in system

    r = (await client.patch(f"/api/skills/{sid}", json={"instructions": "Write in simple Gujarati. Max 2 lines.", "note": "shorter"}, headers=ORIGIN)).json()
    assert r["version"] == 2 and [v["version"] for v in r["versions"]] == [2, 1]
    r = (await client.post(f"/api/skills/{sid}/versions/1/restore", headers=ORIGIN)).json()
    assert r["version"] == 3 and r["instructions"].endswith("End with one question.")

    llm.script_for("Sales Writer", reply(text("કેમ છો! ઓર્ડર ઓટોમેશન વિશે વાત કરીએ?")))
    r = (await client.post(f"/api/skills/{sid}/test", json={"agent_id": writer.id}, headers=ORIGIN)).json()
    assert r["results"][0]["name"] == "Jeweller" and r["results"][0]["output"].startswith("કેમ છો")
    assert (await client.get(f"/api/skills/{sid}")).json()["last_results"][0]["agent"] == "Sales Writer"

    await client.patch(f"/api/skills/{sid}", json={"archived": True}, headers=ORIGIN)
    from app.services.skills import context_for

    assert await context_for(db, writer) == ""  # archived skills drop out of agents' context
    bad = await client.patch(f"/api/agents/{writer.id}", json={"skills": [sid]}, headers=ORIGIN)
    assert bad.status_code == 400 and "archived" in bad.json()["detail"]


# --- feedback --------------------------------------------------------------------------------------------------------


async def test_feedback_becomes_a_lesson_and_good_answers_become_checks(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                                        admin: User, llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    llm.script_for("Chief", reply(text("Our price is Rs 5 lakh.")))
    convo = await _chat(client, "How much is a WhatsApp bot?")
    answer = next(m for m in convo["messages"] if m["role"] == "assistant")
    assert answer["feedback"] is None

    llm.script(reply(text("- Never quote a price without checking the pricing doc (knowledge_search).")))
    r = (await client.put(f"/api/messages/{answer['id']}/feedback", json={"rating": -1, "comment": "Wrong price, check pricing"}, headers=ORIGIN)).json()
    assert r["learning"] is True
    await queue.wait_idle()
    chief = await _agent(db, "Chief")
    note = (await db.execute(select(Memory).where(Memory.source == "feedback"))).scalars().one()
    assert note.agent_id == chief.id and "pricing doc" in note.content
    assert (await db.execute(select(Feedback))).scalars().one().lesson.startswith("- Never quote")
    convo = (await client.get(f"/api/conversations/{convo['conversation']['id']}")).json()
    assert next(m for m in convo["messages"] if m["role"] == "assistant")["feedback"] == -1

    calls = len(llm.calls)
    r = (await client.put(f"/api/messages/{answer['id']}/feedback", json={"rating": 1}, headers=ORIGIN)).json()
    await queue.wait_idle()
    assert r["learning"] is False and len(llm.calls) == calls  # a plain 👍 costs nothing

    r = (await client.post(f"/api/messages/{answer['id']}/save-check", headers=ORIGIN)).json()
    case = await db.get(EvalCase, r["id"])
    assert case.agent_id == chief.id and case.prompt == "How much is a WhatsApp bot?" and "Rs 5 lakh" in case.criteria


# --- quality checks --------------------------------------------------------------------------------------------------


async def test_quality_check_runs_read_only_and_is_judged(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                          llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    writer = await _agent(db, "Sales Writer")
    r = await client.post(f"/api/agents/{writer.id}/checks", json={"name": "Gujarati follow-up", "prompt": "Write a follow-up to Kiran Gems in Gujarati.",
                                                                  "criteria": "In Gujarati, under 3 lines, ends with a question."}, headers=ORIGIN)  # fmt: skip
    case_id = r.json()["id"]
    llm.script_for("Sales Writer", reply(text("કેમ છો? વાત કરીએ?")))
    llm.script(reply(text('{"score": 8, "passed": true, "notes": "Gujarati, short, ends with a question."}')))
    assert (await client.post(f"/api/checks/{case_id}/run", headers=ORIGIN)).status_code == 202
    await queue.wait_idle()

    offered = {t["name"] for t in llm.calls_for("Sales Writer")[0]["tools"]}
    assert "send_whatsapp" not in offered and "leads_upsert" not in offered and "save_deliverable" not in offered  # read-only only
    assert "leads_query" in offered and "knowledge_search" in offered
    assert (await db.execute(select(Approval))).first() is None

    checks = (await client.get(f"/api/agents/{writer.id}/checks")).json()
    run = checks[0]["runs"][0]
    assert run["status"] == "done" and run["score"] == 8 and run["passed"] is True and run["output"].startswith("કેમ છો")
    assert run["agent_version"] is None  # no config change recorded yet

    # A garbled verdict still produces a result (no crash), and run-all goes through every check.
    llm.script_for("Sales Writer", reply(text("Hello")))
    llm.script(reply(text("score: great")))
    r = (await client.post(f"/api/agents/{writer.id}/checks/run", headers=ORIGIN)).json()
    await queue.wait_idle()
    last = await db.get(EvalRun, r["run_ids"][0])
    assert last.status == "done" and last.score is None and last.notes == "score: great"
    assert (await client.post(f"/api/checks/{case_id}/run", headers=ORIGIN)).status_code == 202
    await queue.wait_idle()
    assert len((await db.execute(select(EvalRun))).scalars().all()) == 3
    assert (await db.execute(select(Message))).first() is None  # checks never post into chats
