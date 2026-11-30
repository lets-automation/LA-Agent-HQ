"""Phase A: team awareness, plan-limit guard (fallback / hold / limited), agent config history, Board alerts."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm import cli_backend, gateway
from app.models import Agent, AgentRevision, Alert, Company, Run, User
from app.runtime import queue, scheduler
from app.runtime.executor import execute_tool
from app.services import alerts, engines
from app.services.agents import roster_text
from app.tools.base import ToolContext, tools_for
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN
from tests.test_runtime import at


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def _company(db: AsyncSession) -> Company:
    return (await db.execute(select(Company))).scalars().one()


# --- team awareness --------------------------------------------------------------------------------------------------


async def test_every_agent_sees_the_team(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                         llm: FakeAnthropic) -> None:  # fmt: skip
    chief = await _agent(db, "Chief")
    roster = await roster_text(db, chief.id)
    assert "- Chief (you)" in roster and "  - Research Analyst" in roster and "  - Lead Hunter" in roster

    # The roster is in the system prompt of a real chat turn, and team_list is offered to every agent.
    llm.script(reply(text("We have six specialists.")))
    await login(client, admin.email)
    conv = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    async with client.stream("POST", f"/api/conversations/{conv['id']}/messages", json={"content": "Who is on the team?"}, headers=ORIGIN) as r:
        async for _ in r.aiter_lines():
            pass
    system = json.dumps(llm.calls[0]["system"])
    assert "Your team right now" in system and "Sales Writer" in system
    assert "team_list" in {t["name"] for t in llm.calls[0]["tools"]}

    hunter = await _agent(db, "Lead Hunter")
    assert "team_list" not in hunter.tools and "team_list" in {t["name"] for t in tools_for(hunter.tools, hunter.model)}
    out, is_error, _ = await execute_tool(ToolContext(agent_id=hunter.id), "team_list", {})
    assert not is_error and "## Chief" in out and "## Lead Hunter (you)" in out and "reports to: Chief" in out


# --- config history --------------------------------------------------------------------------------------------------


async def test_agent_edits_are_versioned_and_restorable(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    writer = await _agent(db, "Sales Writer")
    original = writer.system_prompt
    await login(client, admin.email)
    r = await client.patch(f"/api/agents/{writer.id}", json={"system_prompt": "Write short, warm WhatsApp follow-ups in Gujarati.", "title": "Closer"},
                           headers=ORIGIN)  # fmt: skip
    assert r.status_code == 200
    revs = (await client.get(f"/api/agents/{writer.id}/revisions")).json()
    assert [v["version"] for v in revs] == [2, 1]  # v1 = setup before history existed
    assert set(revs[0]["changes"]) == {"system_prompt", "title"} and revs[0]["changes"]["title"]["new"] == "Closer"
    assert revs[0]["changed_by"] == f"user:{admin.id}"

    r = await client.post(f"/api/agents/{writer.id}/revisions/1/restore", headers=ORIGIN)
    assert r.status_code == 200 and r.json()["revision"]["reason"] == "Restored version 1"
    await db.refresh(writer)
    assert writer.system_prompt == original and writer.title != "Closer"
    assert (await client.get(f"/api/agents/{writer.id}/revisions")).json()[0]["version"] == 3

    # An agent changing a report's instructions is recorded too (who + why).
    chief = await _agent(db, "Chief")
    out, is_error, _ = await execute_tool(ToolContext(agent_id=chief.id), "update_agent_instructions",
                                          {"agent": "Sales Writer", "system_prompt": "Follow up within 24 hours, always politely.", "reason": "Faster replies"})  # fmt: skip
    assert not is_error, out
    last = (await db.execute(select(AgentRevision).where(AgentRevision.agent_id == writer.id).order_by(AgentRevision.version.desc()))).scalars().first()
    assert last and last.version == 4 and last.changed_by == f"agent:{chief.id}" and last.reason == "Faster replies"


async def test_new_agents_start_at_version_1(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    r = await client.post("/api/agents", json={"name": "Gujarati Translator", "system_prompt": "Translate English to Gujarati accurately."},
                          headers=ORIGIN)  # fmt: skip
    revs = (await client.get(f"/api/agents/{r.json()['id']}/revisions")).json()
    assert [(v["version"], v["reason"]) for v in revs] == [(1, "Created")]


# --- alerts ----------------------------------------------------------------------------------------------------------


async def test_budget_alerts_fire_once_per_threshold(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                     llm: FakeAnthropic) -> None:  # fmt: skip
    c = await _company(db)
    c.monthly_budget_usd = 0.03  # each call below costs $0.026 on Opus 5.5
    await db.commit()
    llm.script(reply(text("a"), input_tokens=4000, output_tokens=500), reply(text("b"), input_tokens=4000, output_tokens=500))
    await gateway.complete(model="claude-opus-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    titles = [a.title for a in (await db.execute(select(Alert))).scalars()]
    assert titles == ["The company has used 80% of this month's budget"], titles
    await gateway.complete(model="claude-opus-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    titles = [a.title for a in (await db.execute(select(Alert).order_by(Alert.id))).scalars()]
    assert titles[-1] == "Budget used up for the company" and len(titles) == 2
    with pytest.raises(gateway.BudgetExceeded):  # over budget now
        await gateway.complete(model="claude-opus-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    await alerts.check_budgets(None)  # re-checking doesn't duplicate
    assert len((await db.execute(select(Alert))).scalars().all()) == len(titles)

    await login(client, admin.email)
    data = (await client.get("/api/alerts")).json()
    assert data["unread"] == len(titles) and data["alerts"][0]["kind"] == "budget"
    await client.post("/api/alerts/read", json={}, headers=ORIGIN)
    assert (await client.get("/api/alerts")).json()["unread"] == 0


# --- plan-limit guard ------------------------------------------------------------------------------------------------


def _limits(engine: str, used: float, *, status: str = "allowed", minutes: int = 60) -> None:
    reset = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()
    engines.save_limits(engine, {"status": status, "windows": [{"key": "five_hour", "label": "5-hour window", "used_percent": used,
                                                                "resets_at": reset}]})  # fmt: skip


async def _use(db: AsyncSession, engine: str, **guard: Any) -> None:
    c = await _company(db)
    c.settings_json = {**(c.settings_json or {}), "llm_backend": engine, "plan_guard": guard}
    await db.commit()


async def test_guard_switches_to_fallback_near_the_limit(company: None, db: AsyncSession, llm: FakeAnthropic,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "sk-ant-api03-test")
    await _use(db, "claude-cli", fallback=["api"])
    _limits("claude-cli", 99)
    llm.script(reply(text("answered by the API")))
    out, usage = await gateway.complete(model="claude-haiku-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    assert out == "answered by the API" and usage.model == "claude-haiku-5-5" and len(llm.calls) == 1
    alert = (await db.execute(select(Alert).where(Alert.kind == "plan_limit"))).scalars().one()
    assert alert.title == "Agents switched to your API key"


async def test_guard_retries_on_fallback_when_plan_runs_out_mid_call(company: None, db: AsyncSession, llm: FakeAnthropic,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "sk-ant-api03-test")
    await _use(db, "claude-cli", fallback=["api"])

    async def out_of_plan(**_kw: Any) -> Any:
        raise cli_backend.CLIError("usage limit", limited=True)

    monkeypatch.setattr(cli_backend, "stream", out_of_plan)
    llm.script(reply(text("fallback reply")))
    out, _ = await gateway.complete(model="claude-haiku-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    assert out == "fallback reply" and engines.plan_state("claude-cli")["limited"]


async def test_guard_refuses_when_limited_without_fallback(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    await _use(db, "claude-cli")
    _limits("claude-cli", 100, status="rejected")
    with pytest.raises(gateway.BudgetExceeded, match="usage limit is reached"):
        await gateway.complete(model="claude-haiku-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    assert llm.calls == []
    assert (await db.execute(select(Alert).where(Alert.level == "critical"))).scalars().first() is not None


async def test_scheduler_holds_scheduled_work_near_the_limit(company: None, db: AsyncSession, llm: FakeAnthropic,
                                                             client: httpx.AsyncClient, admin: User) -> None:  # fmt: skip
    await _use(db, "claude-cli", hold_percent=90)
    _limits("claude-cli", 93)
    # 09:00 Monday: the Lead Hunter's "Morning lead hunt" duty is due, but the plan is at 93%.
    assert await scheduler.tick(at(9)) == []
    await queue.wait_idle()
    assert (await db.execute(select(Run))).first() is None and llm.calls == []
    alert = (await db.execute(select(Alert).where(Alert.kind == "plan_limit"))).scalars().one()
    assert alert.title.startswith("Scheduled agent work paused")

    await login(client, admin.email)
    g = (await client.get("/api/engines/guard")).json()
    assert g["level"] == "hold" and g["used_percent"] == 93 and g["active_name"] == "Claude plan"

    r = await client.put("/api/engines/guard", json={"fallback": ["codex-cli", "claude-cli"], "warn_percent": 70, "hold_percent": 85,
                                                    "switch_percent": 95}, headers=ORIGIN)  # fmt: skip
    assert r.status_code == 200 and r.json()["fallback"] == ["codex-cli"]  # the active engine can't be its own fallback
    bad = await client.put("/api/engines/guard", json={"warn_percent": 95, "hold_percent": 90}, headers=ORIGIN)
    assert bad.status_code == 400
