"""Group B: company style guide, automatic quality re-checks with regression alerts, self-healing runs, Needs attention."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.llm import gateway
from app.models import Agent, Alert, EvalRun, InboxItem, Run, RunStatus, Task, TaskComment, TaskStatus, User
from app.runtime import agent_loop, queue, scheduler
from app.services import tasks as task_svc
from app.services.skills import context_for
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


# --- company style guide ----------------------------------------------------------------------------------------------


async def test_company_wide_skill_reaches_every_agent(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    sk = (await client.post("/api/skills", json={"name": "Brand voice", "instructions": "Warm, short, never pushy. Sign as Lets Automation."}, headers=ORIGIN)).json()
    ops = await _agent(db, "Ops Reporter")
    assert "Brand voice" not in await context_for(db, ops)  # not attached, not company-wide yet
    r = (await client.patch(f"/api/skills/{sk['id']}", json={"company_wide": True}, headers=ORIGIN)).json()
    assert r["company_wide"] is True
    ctx = await context_for(db, ops)
    assert "## Company style guide: Brand voice" in ctx and "never pushy" in ctx
    own = (await client.get("/api/companies")).json()[0]
    template = (await client.get(f"/api/companies/{own['id']}/export")).json()
    assert template["skills"][0]["company_wide"] is True


# --- automatic quality re-checks ----------------------------------------------------------------------------------------


async def test_setup_change_reruns_checks_and_alerts_on_drop(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                             llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    writer = await _agent(db, "Sales Writer")
    case_id = (await client.post(f"/api/agents/{writer.id}/checks", json={"name": "Gujarati follow-up", "prompt": "Follow up with Kiran Gems in Gujarati.",
                                                                         "criteria": "Gujarati, short, ends with a question."}, headers=ORIGIN)).json()["id"]  # fmt: skip
    llm.script_for("Sales Writer", reply(text("કેમ છો? વાત કરીએ?")), reply(text("Hello, buy our product now.")))
    llm.script(reply(text('{"score": 8, "passed": true, "notes": "Good."}')), reply(text('{"score": 3, "passed": false, "notes": "English, pushy."}')))
    await client.post(f"/api/checks/{case_id}/run", headers=ORIGIN)
    await queue.wait_idle()

    r = await client.patch(f"/api/agents/{writer.id}", json={"system_prompt": "Write in English and push for a sale every time."}, headers=ORIGIN)
    assert r.status_code == 200
    await queue.wait_idle()  # the re-check runs right after the change (delay 0 in tests)
    runs = (await db.execute(select(EvalRun).order_by(EvalRun.id))).scalars().all()
    assert [r.score for r in runs] == [8, 3] and runs[1].agent_version == 2
    alert = (await db.execute(select(Alert).where(Alert.kind == "quality"))).scalars().one()
    assert alert.title == "Quality dropped for Sales Writer after its latest change (v2)" and "8 → 3" in alert.body

    calls = len(llm.calls)
    await client.patch(f"/api/agents/{writer.id}", json={"avatar": "🖊️"}, headers=ORIGIN)  # cosmetic: no re-check
    await queue.wait_idle()
    assert len(llm.calls) == calls


# --- self-healing runs ----------------------------------------------------------------------------------------------------


async def _assign(db: AsyncSession, agent: Agent, title: str) -> Task:
    task = await task_svc.create_task(db, title=title, created_by="user:1", description="Do it.", assignee_id=agent.id)
    await queue.commit_and_wake(db)
    return task


def _fail_with(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> list[int]:
    calls: list[int] = []

    async def broken(**_kw: Any) -> Any:
        calls.append(1)
        raise exc

    monkeypatch.setattr(agent_loop.gateway, "stream", broken)
    return calls


async def _due_now(db: AsyncSession) -> None:
    for r in (await db.execute(select(Run).where(Run.retry_at.is_not(None)))).scalars():
        r.retry_at = utcnow() - timedelta(seconds=1)
    await db.commit()


async def test_failed_runs_retry_with_backoff_then_need_attention(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                                  llm: FakeAnthropic, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    hunter = await _agent(db, "Lead Hunter")
    calls = _fail_with(monkeypatch, gateway.LLMError("Claude is having trouble right now. Please try again in a moment."))
    task = await _assign(db, hunter, "Find 5 jewellers")
    await queue.wait_idle()
    run = (await db.execute(select(Run).where(Run.agent_id == hunter.id))).scalars().one()
    assert run.status == RunStatus.failed and run.attempt == 1
    assert timedelta(minutes=1) < run.retry_at - utcnow() <= timedelta(minutes=2)
    comment = (await db.execute(select(TaskComment).where(TaskComment.task_id == task.id))).scalars().one()
    assert "retry automatically in 2 min (attempt 2 of 3)" in comment.body
    assert (await db.execute(select(InboxItem).where(InboxItem.agent_id == hunter.id, InboxItem.read.is_(False)))).first() is not None

    for expected_attempt in (2, 3):
        await _due_now(db)
        assert len(await scheduler._retry_failed_runs()) == 1
        await queue.wait_idle()
        latest = (await db.execute(select(Run).where(Run.agent_id == hunter.id).order_by(Run.id.desc()))).scalars().first()
        assert latest.attempt == expected_attempt and latest.status == RunStatus.failed
    assert latest.retry_at is None and len(calls) == 3  # gave up after 3 tries
    alert = (await db.execute(select(Alert).where(Alert.kind == "run"))).scalars().one()
    assert alert.title == "Lead Hunter's work needs attention"

    await login(client, admin.email)
    att = (await client.get("/api/attention")).json()
    assert att["total"] >= 1 and att["failed_runs"][0]["id"] == latest.id and att["failed_runs"][0]["attempt"] == 3

    monkeypatch.undo()  # Claude is back: a manual retry fixes it and the failure leaves the list
    llm.script_for("Lead Hunter", reply(text("5 jewellers found.")))
    r = await client.post(f"/api/runs/{latest.id}/retry", headers=ORIGIN)
    assert r.status_code == 202
    await queue.wait_idle()
    await db.refresh(task)
    assert task.status == TaskStatus.review and task.result_summary == "5 jewellers found."
    assert (await client.get("/api/attention")).json()["failed_runs"] == []


async def test_budget_and_limit_failures_are_not_retried(company: None, db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    hunter = await _agent(db, "Lead Hunter")
    _fail_with(monkeypatch, gateway.BudgetExceeded("This month's AI budget ($90.00) is used up."))
    await _assign(db, hunter, "Find leads")
    await queue.wait_idle()
    run = (await db.execute(select(Run).where(Run.agent_id == hunter.id))).scalars().one()
    assert run.status == RunStatus.failed and run.retry_at is None
    # Budget/kill-switch refusals don't add a "needs attention" alert per run: the budget alert already says it.
    assert (await db.execute(select(Alert).where(Alert.kind == "run"))).first() is None
    # Other failures a retry can't fix still do.
    _fail_with(monkeypatch, gateway.LLMError("Your Claude plan's usage limit is reached"))
    await _assign(db, hunter, "Find more leads")
    await queue.wait_idle()
    assert (await db.execute(select(Alert).where(Alert.kind == "run"))).scalars().one() is not None
    assert agent_loop.is_retryable(gateway.LLMError("Your Claude plan's usage limit is reached")) is False
    assert agent_loop.is_retryable(gateway.LLMError("Can't reach Claude. Check the server's internet connection.")) is True


async def test_attention_lists_blocked_tasks(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    hunter = await _agent(db, "Lead Hunter")
    task = await task_svc.create_task(db, title="Scrape a site", created_by="user:1")
    task.assignee_agent_id, task.status, task.result_summary = hunter.id, TaskStatus.blocked, "The site needs a login."
    await db.commit()
    await login(client, admin.email)
    att = (await client.get("/api/attention")).json()
    assert att["blocked_tasks"] == [{"id": task.id, "title": "Scrape a site", "agent": "Lead Hunter", "reason": "The site needs a login."}]
    assert json.dumps(att)  # serialisable
