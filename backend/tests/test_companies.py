"""Phase 9: several companies in one deployment: isolated data, own API key, templates, delete."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenancy
from app.llm import gateway
from app.models import Agent, Company, EvalCase, Lead, LLMUsage, Routine, Skill, User
from app.runtime import events, queue, scheduler
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN
from tests.test_runtime import at


async def _new_company(client: httpx.AsyncClient, name: str = "Acme Diamonds", **kw: Any) -> dict[str, Any]:
    r = await client.post("/api/companies", json={"name": name, "key_env": "ACME_ANTHROPIC_API_KEY", **kw}, headers=ORIGIN)
    assert r.status_code == 201, r.text
    return r.json()["company"]


async def _switch(client: httpx.AsyncClient, company_id: int) -> None:
    r = await client.post("/api/companies/switch", json={"company_id": company_id}, headers=ORIGIN)
    assert r.status_code == 200, r.text


async def test_companies_are_isolated(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    bad = await client.post("/api/companies", json={"name": "Acme", "key_env": "lowercase-bad"}, headers=ORIGIN)
    assert bad.status_code == 400 and "variable" in bad.json()["detail"]
    acme = await _new_company(client)
    assert acme["agents"] == 7 and not acme["primary"] and acme["key_env"] == "ACME_ANTHROPIC_API_KEY" and acme["key_set"] is False

    listing = (await client.get("/api/companies")).json()
    assert [(c["primary"], c["current"]) for c in listing] == [(True, True), (False, False)]
    own_agents = {a["id"] for a in (await client.get("/api/agents")).json()}
    r = await client.post("/api/leads", json={"company": "Kiran Gems", "city": "Surat", "phone": "+91 98250 11111"}, headers=ORIGIN)
    own_lead = r.json()["id"]

    await _switch(client, acme["id"])
    acme_agents = (await client.get("/api/agents")).json()
    assert len(acme_agents) == 7 and not own_agents & {a["id"] for a in acme_agents}  # same names, different rows
    assert (await client.get("/api/leads")).json()["leads"] == []
    assert (await client.get(f"/api/agents/{next(iter(own_agents))}")).status_code == 404  # other company's ids are invisible
    assert (await client.get(f"/api/leads/{own_lead}/messages")).status_code == 404
    # The same phone number can be a lead in both companies.
    r = await client.post("/api/leads", json={"company": "Kiran Gems", "city": "Surat", "phone": "+91 98250 11111"}, headers=ORIGIN)
    assert r.status_code == 201
    assert next(c for c in (await client.get("/api/companies")).json() if c["current"])["id"] == acme["id"]

    await _switch(client, listing[0]["id"])
    assert [ld["id"] for ld in (await client.get("/api/leads")).json()["leads"]] == [own_lead]
    total = (await db.execute(select(func.count()).select_from(Lead).execution_options(all_companies=True))).scalar_one()
    assert total == 2


async def test_client_company_uses_its_own_key_never_the_subscription(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                                      llm: FakeAnthropic, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    await login(client, admin.email)
    acme = await _new_company(client)
    own = (await db.execute(select(Company).order_by(Company.id))).scalars().first()
    own.settings_json = {**(own.settings_json or {}), "llm_backend": "claude-cli"}
    await db.commit()

    await _switch(client, acme["id"])
    eng = (await client.get("/api/engines")).json()
    assert eng["client"] is True and eng["active"] == "api" and eng["key_env"] == "ACME_ANTHROPIC_API_KEY"
    r = await client.put("/api/engines/active", json={"engine": "claude-cli"}, headers=ORIGIN)
    assert r.status_code == 400 and "own API key" in r.json()["detail"]

    gateway.set_client(None)  # real key lookup (no fake client) for this check
    try:
        with tenancy.use_company(acme["id"]), pytest.raises(gateway.LLMError, match="ACME_ANTHROPIC_API_KEY"):
            gateway.get_client(await db.get(Company, acme["id"]))
        monkeypatch.setenv("ACME_ANTHROPIC_API_KEY", "sk-ant-api03-acme")
        with tenancy.use_company(acme["id"]):
            c = gateway.get_client(await db.get(Company, acme["id"]))
        assert c.api_key == "sk-ant-api03-acme"
    finally:
        gateway.set_client(llm)

    # Calls in the client company go to the API (never the founder's Claude plan) and are billed to that company.
    llm.script(reply(text("Hello from Acme"), input_tokens=1000, output_tokens=100))
    with tenancy.use_company(acme["id"]):
        out, usage = await gateway.complete(model="claude-haiku-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    assert out == "Hello from Acme" and usage.company_id == acme["id"] and usage.cost_usd > 0
    with tenancy.use_company(own.id):
        assert await gateway.spent_this_month() == 0  # the founder's budget isn't touched
    assert (await db.execute(select(LLMUsage))).scalars().one().model == "claude-haiku-5-5"


async def test_runs_and_scheduler_stay_inside_their_company(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                            llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    acme = await _new_company(client, start="blank")
    assert acme["agents"] == 1
    await _switch(client, acme["id"])
    llm.script(reply(text("Hi, I'm Acme's Chief.")))
    conv = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    async with client.stream("POST", f"/api/conversations/{conv['id']}/messages", json={"content": "Who is on the team?"}, headers=ORIGIN) as r:
        async for _ in r.aiter_lines():
            pass
    await queue.wait_idle()
    system = json.dumps(llm.calls[0]["system"])
    assert "Your team right now" in system and "Sales Writer" not in system  # only Acme's (blank) team

    seen: list[dict[str, Any]] = []
    async with events.subscribe() as q:
        with tenancy.use_company(acme["id"]):
            await events.publish({"type": "ping"})
        seen.append(await q.get())
    assert seen[0]["company_id"] == acme["id"]

    # The scheduler visits every company; a paused one is skipped.
    own = (await db.execute(select(Company).order_by(Company.id))).scalars().first()
    with tenancy.use_company(acme["id"]):
        db.add(Routine(name="Acme weekly", instruction="Report.", agent_id=(await db.execute(select(Agent))).scalars().first().id, cron="15 9 * * 1"))
        await db.commit()
    await scheduler.tick(at(9, 15))
    from app.models import Task

    tasks = (await db.execute(select(Task).execution_options(all_companies=True))).scalars().all()
    assert [t.company_id for t in tasks] == [acme["id"]]
    (await db.get(Company, acme["id"])).paused = True
    await db.commit()
    await scheduler.tick(at(9, 15, "2026-10-19"))
    assert len((await db.execute(select(Task).execution_options(all_companies=True))).scalars().all()) == 1
    assert own.id != acme["id"]


async def test_template_export_import_and_delete(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    own = (await client.get("/api/companies")).json()[0]
    writer = next(a for a in (await client.get("/api/agents")).json() if a["name"] == "Sales Writer")
    skill = (await client.post("/api/skills", json={"name": "Gujarati follow-up", "instructions": "Write in simple Gujarati, max 3 lines."}, headers=ORIGIN)).json()
    await client.put(f"/api/skills/{skill['id']}/agents", json={"agent_ids": [writer["id"]]}, headers=ORIGIN)
    await client.post("/api/routines", json={"name": "Daily scan", "instruction": "Find 5 leads.", "agent_id": writer["id"], "cron": "0 9 * * *"}, headers=ORIGIN)
    await client.post(f"/api/agents/{writer['id']}/checks", json={"name": "Tone", "prompt": "Follow up with Kiran", "criteria": "Polite, short"}, headers=ORIGIN)
    await client.patch(f"/api/agents/{writer['id']}", json={"tools": [*writer["tools"], "mcp:sheets"]}, headers=ORIGIN)

    r = await client.get(f"/api/companies/{own['id']}/export")
    assert r.headers["content-disposition"].startswith("attachment") and "template.json" in r.headers["content-disposition"]
    template = r.json()
    assert template["format"] == "la-agent-hq/company-template" and len(template["agents"]) == 7
    assert "anthropic_key_env" not in json.dumps(template) and "sk-ant" not in json.dumps(template)
    template["agents"][1]["tools"].append("tool_that_does_not_exist")

    r = await client.post("/api/companies", json={"name": "Client Two", "key_env": "CLIENT2_ANTHROPIC_API_KEY", "start": "template",
                                                  "template": template}, headers=ORIGIN)  # fmt: skip
    assert r.status_code == 201, r.text
    created, warnings = r.json()["company"], r.json()["warnings"]
    assert created["agents"] == 7 and any("tool_that_does_not_exist" in w for w in warnings)
    with tenancy.use_company(created["id"]):
        sw = (await db.execute(select(Agent).where(Agent.name == "Sales Writer"))).scalars().one()
        sk = (await db.execute(select(Skill))).scalars().one()
        assert sw.skills == [sk.id] and "mcp:sheets" in sw.tools and sw.company_id == created["id"]
        assert (await db.execute(select(Routine))).scalars().one().agent_id == sw.id
        assert (await db.execute(select(EvalCase))).scalars().one().agent_id == sw.id
    bad = await client.post("/api/companies", json={"name": "X3", "key_env": "X3_KEY", "start": "template", "template": {"format": "nope"}}, headers=ORIGIN)
    assert bad.status_code == 400

    assert (await client.post(f"/api/companies/{own['id']}/delete", json={"confirm_name": own["name"]}, headers=ORIGIN)).status_code == 400
    assert (await client.post(f"/api/companies/{created['id']}/delete", json={"confirm_name": "wrong"}, headers=ORIGIN)).status_code == 400
    assert (await client.post(f"/api/companies/{created['id']}/delete", json={"confirm_name": "Client Two"}, headers=ORIGIN)).status_code == 200
    left = (await db.execute(select(func.count()).select_from(Agent).where(Agent.company_id == created["id"]).execution_options(all_companies=True))).scalar_one()
    assert left == 0 and len((await client.get("/api/companies")).json()) == 1
