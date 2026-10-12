"""Phase 1: LLM gateway (budget guard + usage ledger), chat with the Chief, file upload, budget page."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import gateway
from app.llm.gateway import BudgetExceeded, CallMeta
from app.llm.pricing import cost_usd
from app.models import Agent, Company, LLMUsage, Message, User
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, search, text
from tests.pdf import make_pdf

ORIGIN = {"Origin": "http://testserver"}
PDF = make_pdf("Our setup price is 49999 rupees")


def sse_events(body: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]


async def _chief(db: AsyncSession) -> Agent:
    return (await db.execute(select(Agent).where(Agent.is_chief.is_(True)))).scalars().one()


async def _spend(db: AsyncSession, amount: float, agent_id: int | None = None) -> None:
    db.add(LLMUsage(agent_id=agent_id, model="claude-opus-5-5", cost_usd=amount))
    await db.commit()


# --- gateway -------------------------------------------------------------------------------------------------


async def test_gateway_logs_tokens_and_cost(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    chief = await _chief(db)
    llm.script(reply(text("hi"), input_tokens=2000, output_tokens=500, web_searches=2))
    final, usage = await gateway.stream(model=chief.model, system="s", messages=[{"role": "user", "content": "x"}],
                                        meta=CallMeta(agent_id=chief.id, task_id=7, purpose="chat"))  # fmt: skip
    assert final.content[0].text == "hi"
    expected = cost_usd("claude-opus-5-5", input_tokens=2000, output_tokens=500, web_searches=2)
    assert usage.cost_usd == pytest.approx(expected)
    assert expected == pytest.approx(2000 * 4 / 1e6 + 500 * 20 / 1e6 + 0.02)
    row = (await db.execute(select(LLMUsage))).scalars().one()
    assert (row.agent_id, row.task_id, row.input_tokens, row.output_tokens) == (chief.id, 7, 2000, 500)
    # Opus/Sonnet calls opt into server-side refusal fallbacks; the API key is the only credential used.
    assert llm.calls[0]["fallbacks"] == "default"
    assert llm.calls[0]["thinking"] == {"type": "adaptive"}


async def test_gateway_refuses_when_company_budget_used_up(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    c = (await db.execute(select(Company))).scalars().one()
    c.monthly_budget_usd = 5.0
    await db.commit()
    await _spend(db, 5.0)
    with pytest.raises(BudgetExceeded, match="budget"):
        await gateway.stream(model="claude-opus-5-5", system="s", messages=[{"role": "user", "content": "x"}], meta=CallMeta())
    assert llm.calls == []  # refused before any API call


async def test_gateway_refuses_when_agent_budget_used_up(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    chief = await _chief(db)
    await _spend(db, chief.monthly_budget_usd, agent_id=chief.id)
    with pytest.raises(BudgetExceeded, match="Chief's monthly budget"):
        await gateway.stream(model=chief.model, system="s", messages=[{"role": "user", "content": "x"}], meta=CallMeta(agent_id=chief.id))
    # Another agent still has budget.
    other = (await db.execute(select(Agent).where(Agent.name == "Research Analyst"))).scalars().one()
    await gateway.stream(model=other.model, system="s", messages=[{"role": "user", "content": "x"}], meta=CallMeta(agent_id=other.id))
    assert len(llm.calls) == 1


async def test_gateway_refuses_when_company_paused(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    c = (await db.execute(select(Company))).scalars().one()
    c.paused = True
    await db.commit()
    with pytest.raises(BudgetExceeded, match="paused"):
        await gateway.stream(model="claude-opus-5-5", system="s", messages=[{"role": "user", "content": "x"}], meta=CallMeta())


# --- chat API ------------------------------------------------------------------------------------------------


async def _new_chat(client: httpx.AsyncClient) -> dict[str, Any]:
    r = await client.post("/api/conversations", json={}, headers=ORIGIN)
    assert r.status_code == 201, r.text
    return r.json()


async def test_chat_with_chief_streams_and_saves(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    conv = await _new_chat(client)
    assert conv["agent_name"] == "Chief"
    llm.script(reply(search("AI agencies Surat"), text("Here is **the plan**."), web_searches=1), reply(text("Weekly plan")))

    r = await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "Plan this week"}, headers=ORIGIN)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = sse_events(r.text)
    types = [e["type"] for e in events]
    assert types[0] == "start" and "text" in types and "done" in types
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Here is **the plan**."
    steps = [e for e in events if e["type"] == "step" and e["status"] == "done"]
    assert steps[0]["summary"] == "Searched web: AI agencies Surat"
    done = next(e for e in events if e["type"] == "done")["message"]
    assert done["status"] == "complete" and done["cost_usd"] > 0
    assert next(e for e in events if e["type"] == "title")["title"] == "Weekly plan"

    # The system prompt carries the Chief's role + mission, with a cache breakpoint on the stable prefix.
    system = llm.calls[0]["system"]
    assert "You are the Chief" in system[0]["text"] and system[0]["cache_control"] == {"type": "ephemeral"}
    assert {t["name"] for t in llm.calls[0]["tools"]} >= {"web_search", "web_fetch"}

    detail = (await client.get(f"/api/conversations/{conv['id']}")).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["conversation"]["title"] == "Weekly plan"
    listed = (await client.get("/api/conversations")).json()
    assert listed[0]["id"] == conv["id"]

    budget = (await client.get("/api/budget")).json()
    assert budget["spent"] > 0 and budget["calls"] == 2
    chief_row = next(a for a in budget["by_agent"] if a["name"] == "Chief")
    assert chief_row["cost"] == pytest.approx(budget["spent"], abs=1e-3)


async def test_uploaded_pdf_text_reaches_the_model(client: httpx.AsyncClient, admin: User, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    up = await client.post("/api/files", files={"file": ("pricing.pdf", PDF, "application/pdf")}, headers=ORIGIN)
    assert up.status_code == 201, up.text
    assert up.json()["has_text"] is True
    conv = await _new_chat(client)
    llm.script(reply(text("It is 49999 rupees.")))
    r = await client.post(f"/api/conversations/{conv['id']}/messages",
                          json={"content": "What's our setup price?", "file_ids": [up.json()["id"]]}, headers=ORIGIN)  # fmt: skip
    assert r.status_code == 200
    user_turn = llm.calls[0]["messages"][-1]["content"]
    assert 'name="pricing.pdf"' in user_turn[0]["text"] and "49999" in user_turn[0]["text"]
    assert user_turn[-1]["text"] == "What's our setup price?"
    # The file can be downloaded again by its owner.
    dl = await client.get(f"/api/files/{up.json()['id']}")
    assert dl.status_code == 200 and dl.content == PDF


async def test_upload_rejects_unsupported_type(client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    r = await client.post("/api/files", files={"file": ("run.exe", b"MZ...", "application/octet-stream")}, headers=ORIGIN)
    assert r.status_code == 400 and "isn't supported" in r.json()["detail"]


async def test_regenerate_replaces_last_answer(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    conv = await _new_chat(client)
    llm.script(reply(text("first answer")), reply(text("Title")), reply(text("second answer")))
    await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "hello"}, headers=ORIGIN)
    r = await client.post(f"/api/conversations/{conv['id']}/regenerate", headers=ORIGIN)
    assert r.status_code == 200
    msgs = (await client.get(f"/api/conversations/{conv['id']}")).json()["messages"]
    assert [(m["role"], m["content"]) for m in msgs] == [("user", "hello"), ("assistant", "second answer")]


async def test_budget_exceeded_shows_plain_error_in_chat(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    conv = await _new_chat(client)
    await _spend(db, 1000.0)
    r = await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "hi"}, headers=ORIGIN)
    done = next(e for e in sse_events(r.text) if e["type"] == "done")["message"]
    assert done["status"] == "error" and "budget" in done["error"]
    assert llm.calls == []


async def test_rename_delete_and_privacy(client: httpx.AsyncClient, admin: User, staff: User, db: AsyncSession) -> None:
    await login(client, staff.email)
    conv = await _new_chat(client)
    r = await client.patch(f"/api/conversations/{conv['id']}", json={"title": "Textile leads"}, headers=ORIGIN)
    assert r.json()["title"] == "Textile leads"
    # Another user can't see or touch it.
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, admin.email)
    assert (await client.get(f"/api/conversations/{conv['id']}")).status_code == 404
    assert (await client.delete(f"/api/conversations/{conv['id']}", headers=ORIGIN)).status_code == 404
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, staff.email)
    assert (await client.delete(f"/api/conversations/{conv['id']}", headers=ORIGIN)).status_code == 204
    assert (await db.execute(select(Message))).first() is None


async def test_company_settings_admin_only(client: httpx.AsyncClient, admin: User, staff: User) -> None:
    await login(client, staff.email)
    assert (await client.patch("/api/company", json={"monthly_budget_usd": 200}, headers=ORIGIN)).status_code == 403
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, admin.email)
    r = await client.patch("/api/company", json={"monthly_budget_usd": 120, "paused": True}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["monthly_budget_usd"] == 120 and r.json()["paused"] is True


def _api_error(status: int, message: str) -> Exception:
    import anthropic
    import httpx2

    body = {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
    response = httpx2.Response(status, json=body, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    return anthropic.BadRequestError(f"Error code: {status} - {body}", response=response, body=body)


def test_out_of_credits_and_bad_requests_read_plainly() -> None:
    credits = gateway._plain_error(_api_error(400, "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits."))
    assert str(credits).startswith("Your Anthropic account is out of API credits") and "Error code" not in str(credits)
    other = gateway._plain_error(_api_error(400, "max_tokens: too large"))
    assert str(other) == "Claude rejected the request: max_tokens: too large"
