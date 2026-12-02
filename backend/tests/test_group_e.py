"""Group E: run timeline (model calls + tool steps with timings), usage analytics, OpenTelemetry spans."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import obs
from app.models import Agent, LLMUsage, Mission, Run, RunStatus, User
from app.runtime import queue
from app.services import tasks as task_svc
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text, worker
from tests.test_chat import ORIGIN


@pytest.fixture()
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    assert obs.setup(exporter=exporter)
    yield exporter
    obs.shutdown()


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def _mission_task_run(db: AsyncSession, llm: FakeAnthropic) -> Run:
    analyst = await _agent(db, "Research Analyst")
    chief = await _agent(db, "Chief")
    mission = Mission(title="Competitor scan", brief="Compare WATI and Interakt.", lead_agent_id=chief.id, review_gate=False)
    db.add(mission)
    await db.flush()
    llm.respond_as("Research Analyst", worker("Competitor table"))
    llm.respond_as("Chief", lambda kw: reply(text("Noted.")))
    task = await task_svc.create_task(db, title="Compare prices", created_by="user:1", description="WATI vs Interakt.", assignee_id=analyst.id)
    task.mission_id = mission.id
    await queue.commit_and_wake(db)
    await queue.wait_idle()
    return (await db.execute(select(Run).where(Run.task_id == task.id, Run.agent_id == analyst.id))).scalars().first()


async def test_run_timeline_has_model_calls_and_timed_tool_steps(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                               llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    run = await _mission_task_run(db, llm)
    assert run is not None and run.status == RunStatus.succeeded
    assert all("at" in s and s["ms"] >= 0 for s in run.steps_json)
    rows = (await db.execute(select(LLMUsage).where(LLMUsage.run_id == run.id))).scalars().all()
    assert len(rows) == 2 and all(r.duration_ms >= 0 for r in rows)

    tl = (await client.get(f"/api/runs/{run.id}/timeline")).json()
    kinds = [i["kind"] for i in tl["items"]]
    assert kinds.count("model") == 2 and kinds.count("tool") == 2
    assert [i["label"] for i in tl["items"] if i["kind"] == "tool"] == ["save_deliverable", "task_update"]
    assert tl["calls"] == 2 and tl["tokens"] == 2 * 1200 and tl["total_ms"] >= 0
    assert tl["items"] == sorted(tl["items"], key=lambda i: i["start_ms"])
    assert (await client.get("/api/runs/999999/timeline")).status_code == 404


async def test_usage_analytics_by_person_mission_engine(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                       llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    conv = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    llm.script(reply(text("Hello from the Chief.")), reply(text("Greeting")))
    await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "hi"}, headers=ORIGIN)
    await _mission_task_run(db, llm)
    db.add(LLMUsage(agent_id=None, model="claude-cli:sonnet", purpose="heartbeat", input_tokens=50, output_tokens=5, cost_usd=0.0))
    await db.commit()

    a = (await client.get("/api/budget/analytics")).json()
    people = {p["label"]: p for p in a["person"]}
    assert people[admin.name]["calls"] >= 1 and "Agents on their own" in people
    missions = {m["label"]: m for m in a["mission"]}
    assert missions["Competitor scan"]["calls"] == 2 and missions["Competitor scan"]["tokens"] == 2400
    engines = {e["label"]: e for e in a["engine"]}
    assert engines["Claude plan"] == {"key": "Claude plan", "label": "Claude plan", "calls": 1, "tokens": 55, "cost": 0.0, "avg_ms": 0}
    assert engines["API key"]["cost"] > 0
    assert sum(d["calls"] for d in a["by_day"]) == a["total"]["calls"] == sum(p["calls"] for p in a["person"])
    assert {"chat", "heartbeat"} <= {p["label"] for p in a["purpose"]}
    assert (await client.get("/api/budget/analytics?month=nope")).status_code == 400


async def test_opentelemetry_spans_follow_genai_conventions(company: None, db: AsyncSession, llm: FakeAnthropic,
                                                            spans: InMemorySpanExporter) -> None:  # fmt: skip
    run = await _mission_task_run(db, llm)
    got = spans.get_finished_spans()
    names = [s.name for s in got]
    assert f"invoke_agent {run.trigger}" in names and "execute_tool save_deliverable" in names
    chats = [s for s in got if s.attributes.get("gen_ai.operation.name") == "chat" and s.attributes.get("la.run_id") == run.id]
    assert len(chats) == 2
    assert chats[0].attributes["gen_ai.usage.input_tokens"] == 1000 and chats[0].attributes["gen_ai.system"] == "anthropic"
    agent_span = next(s for s in got if s.attributes.get("gen_ai.operation.name") == "invoke_agent" and s.attributes.get("la.run_id") == run.id)
    assert agent_span.attributes["la.steps"] == 2
    assert all(c.parent is not None and c.parent.span_id == agent_span.context.span_id for c in chats)  # nested under the run
    tool_span = next(s for s in got if s.name == "execute_tool task_update")
    assert tool_span.attributes["gen_ai.tool.name"] == "task_update"


async def test_tracing_off_by_default() -> None:
    assert obs.setup() is False
    with obs.span("chat x", **{"gen_ai.request.model": "x"}) as sp:
        assert sp is None
