"""Work & progress tab: what each agent was asked, what it delivered, and whether it is finished."""

from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, Run, RunStatus, Task, TaskStatus, User
from app.runtime import queue
from app.services import tasks as task_svc
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text, worker
from tests.test_chat import ORIGIN


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def test_work_log_shows_requests_outputs_and_progress(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User,
                                                            staff: User, llm: FakeAnthropic) -> None:  # fmt: skip
    analyst = await _agent(db, "Research Analyst")
    llm.respond_as("Research Analyst", worker("Competitor table"))
    llm.respond_as("Chief", lambda kw: reply(text("Noted.")))
    done = await task_svc.create_task(db, title="Compare WATI and Interakt", created_by=f"user:{admin.id}",
                                      description="Prices and features, as a table.", assignee_id=analyst.id)  # fmt: skip
    await queue.commit_and_wake(db)
    await queue.wait_idle()
    blocked = Task(title="Scrape a private portal", created_by=f"agent:{(await _agent(db, 'Chief')).id}", assignee_agent_id=analyst.id,
                   status=TaskStatus.blocked, description="Needs a login.")  # fmt: skip
    db.add(blocked)
    db.add(Run(agent_id=analyst.id, trigger="duty", status=RunStatus.failed, note="Weekly market scan", error="The AI call failed."))
    db.add(Run(agent_id=analyst.id, trigger="duty", status=RunStatus.skipped, note="Nothing"))  # skipped = no work, not shown
    await db.commit()

    await login(client, admin.email)
    conv = (await client.post("/api/conversations", json={"agent_id": analyst.id}, headers=ORIGIN)).json()
    llm.respond_as("Research Analyst", lambda kw: reply(text("Top 3 CRMs in Surat: …")))
    await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "Which CRMs do Surat traders use?"}, headers=ORIGIN)

    w = (await client.get(f"/api/agents/{analyst.id}/work")).json()
    by_id = {i["id"]: i for i in w["items"]}
    t = by_id[f"task-{done.id}"]
    assert t["state"] == "delivered" and t["asked_by"] == admin.name and t["request"] == "Prices and features, as a table."
    assert t["output"] == "Competitor table is ready." and t["deliverables"][0]["title"] == "Competitor table"
    assert t["attempts"] == 1 and t["finished_at"] and t["cost_usd"] > 0
    b = by_id[f"task-{blocked.id}"]
    assert b["state"] == "blocked" and b["asked_by"] == "Chief"
    duty = next(i for i in w["items"] if i["source"] == "duty")
    assert duty["state"] == "failed" and duty["title"] == "Weekly market scan" and duty["problem"] == "The AI call failed."
    chat = next(i for i in w["items"] if i["source"] == "chat")
    assert chat["request"] == "Which CRMs do Surat traders use?" and chat["output"].startswith("Top 3 CRMs") and chat["state"] == "done"
    s = w["summary"]
    assert s["total"] == 4 and s["finished"] == 2 and s["problems"] == 2 and s["completion_pct"] == 50
    assert s["by_source"] == {"task": 2, "duty": 1, "chat": 1} and s["finished_this_week"] == 2

    # Chats are private: another person sees the agent's tasks and duties, but not the admin's chat.
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, staff.email)
    w2 = (await client.get(f"/api/agents/{analyst.id}/work")).json()
    assert w2["summary"]["by_source"] == {"task": 2, "duty": 1, "chat": 0}
    assert (await client.get("/api/agents/99999/work")).status_code == 404


async def test_new_agent_starts_with_an_empty_work_log(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    ops = await _agent(db, "Ops Reporter")
    w = (await client.get(f"/api/agents/{ops.id}/work")).json()
    assert w["items"] == [] and w["summary"]["total"] == 0 and w["summary"]["completion_pct"] == 0


async def test_alerts_can_be_removed_and_do_not_come_back(company: None, client: httpx.AsyncClient, admin: User) -> None:
    from app.services import alerts

    await login(client, admin.email)
    assert await alerts.fire("plan:claude:hold:w1", kind="plan_limit", title="Scheduled agent work paused: Claude plan at 92%")
    assert await alerts.fire("plan:claude:warn:w1", kind="plan_limit", title="Claude plan at 80%", level="info")
    data = (await client.get("/api/alerts")).json()
    assert data["unread"] == 2
    first = data["alerts"][0]["id"]

    r = (await client.post("/api/alerts/dismiss", json={"ids": [first]}, headers=ORIGIN)).json()
    assert r["removed"] == 1
    data = (await client.get("/api/alerts")).json()
    assert [a["title"] for a in data["alerts"]] == ["Scheduled agent work paused: Claude plan at 92%"] and data["unread"] == 1
    assert not await alerts.fire("plan:claude:warn:w1", kind="plan_limit", title="Claude plan at 80%")  # removed stays removed

    await client.post("/api/alerts/dismiss", json={}, headers=ORIGIN)  # clear all
    assert (await client.get("/api/alerts")).json() == {"alerts": [], "unread": 0}
    assert await alerts.fire("plan:claude:warn:w2", kind="plan_limit", title="Claude plan at 80%")  # a new window still alerts
