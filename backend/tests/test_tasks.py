"""Phase 3: goals, tasks, delegation chain, comments, deliverables, runs."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Agent, Deliverable, InboxItem, InboxKind, Message, Run, RunStatus, Task, TaskStatus, User
from app.runtime import queue
from tests.conftest import login
from tests.fakes import FakeAnthropic, chief_reviewer, is_tool_result_turn, last_user_text, reply, text, tool, worker
from tests.test_chat import ORIGIN, sse_events


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def test_delegation_chain_from_chat_to_report(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    """'Research the top diamond companies and draft outreach' -> tasks, execution, review, report in chat."""
    await login(client, admin.email)
    delegate = reply(text("On it — splitting this into two tasks."),
                     tool("goal_create", {"title": "Win diamond-sector clients", "kind": "goal"}),
                     tool("task_create", {"title": "Research top 10 diamond companies in Surat", "description": "Table with sources.",
                                          "assignee": "Research Analyst", "goal_id": 1, "priority": "high"}),
                     tool("task_create", {"title": "Draft outreach for 3 of them", "description": "Short WhatsApp drafts.",
                                          "assignee": "Sales Writer", "goal_id": 1}))  # fmt: skip

    def chief(kw: dict[str, Any]) -> dict[str, Any]:
        """Answers by what it is asked (its chat turn and its inbox runs can interleave)."""
        first = kw["messages"][0]["content"]
        in_chat = not (isinstance(first, str) and "New items in your inbox" in first)
        if in_chat:
            return reply(text("Delegated: research to the Research Analyst, outreach to the Sales Writer.")) if is_tool_result_turn(kw) else delegate
        return chief_reviewer(kw)

    llm.respond_as("Research Analyst", worker("Top 10 diamond companies"))
    llm.respond_as("Sales Writer", worker("Outreach drafts"))
    llm.respond_as("Chief", chief)

    conv = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    r = await client.post(f"/api/conversations/{conv['id']}/messages",
                          json={"content": "Research the top 10 diamond companies in Surat and draft outreach for 3"}, headers=ORIGIN)  # fmt: skip
    cards = [e["card"] for e in sse_events(r.text) if e["type"] == "card"]
    assert [c["kind"] for c in cards] == ["task", "task"]
    await queue.wait_idle()

    tasks = (await db.execute(select(Task).order_by(Task.id))).scalars().all()
    assert [t.status for t in tasks] == [TaskStatus.done, TaskStatus.done]
    assert all(t.conversation_id == conv["id"] and t.goal_id == 1 for t in tasks)
    analyst, writer = await _agent(db, "Research Analyst"), await _agent(db, "Sales Writer")
    assert [t.assignee_agent_id for t in tasks] == [analyst.id, writer.id]
    delivs = (await db.execute(select(Deliverable).order_by(Deliverable.task_id))).scalars().all()
    assert [(d.task_id, d.agent_id) for d in delivs] == [(tasks[0].id, analyst.id), (tasks[1].id, writer.id)]

    # The worker saw the goal chain (mission -> goal) in its brief.
    brief = last_user_text(llm.calls_for("Research Analyst")[0])
    assert "Goal chain: Mission: Grow Lets Automation" in brief and "Goal: Win diamond-sector clients" in brief

    # The Chief reported back into the same chat with the deliverables attached.
    msgs = (await client.get(f"/api/conversations/{conv['id']}")).json()["messages"]
    report = [m for m in msgs if m["role"] == "assistant" and any(c["kind"] == "deliverable" for c in m["cards"])]
    assert report and "Both tasks are done" in report[-1]["content"]

    # Runs are recorded with costs per task.
    runs = (await db.execute(select(Run).where(Run.task_id == tasks[0].id))).scalars().all()
    assert runs and all(r.status == RunStatus.succeeded for r in runs) and runs[0].cost_usd > 0
    detail = (await client.get(f"/api/tasks/{tasks[0].id}")).json()
    assert detail["cost_usd"] > 0 and detail["goal_chain"][0]["kind"] == "mission" and len(detail["deliverable_list"]) == 1


async def test_board_creates_task_agent_runs_and_comments_wake_it(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                                  llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    analyst = await _agent(db, "Research Analyst")
    llm.respond_as("Research Analyst", worker("Market scan"))
    r = await client.post("/api/tasks", json={"title": "Scan the packaging market", "assignee_id": analyst.id}, headers=ORIGIN)
    assert r.status_code == 201 and r.json()["created_by"] == admin.name
    task_id = r.json()["id"]
    await queue.wait_idle()
    t = (await client.get(f"/api/tasks/{task_id}")).json()
    assert t["status"] == "review" and t["result_summary"] == "Market scan is ready."

    # A Board comment lands in the assignee's inbox and wakes it.
    n_before = len(llm.calls_for("Research Analyst"))
    llm.script_for("Research Analyst", reply(tool("task_comment", {"task_id": task_id, "body": "Added two more sources."})), reply(text("Replied.")))
    r = await client.post(f"/api/tasks/{task_id}/comments", json={"body": "Please add sources for each row."}, headers=ORIGIN)
    assert r.status_code == 201
    await queue.wait_idle()
    calls = llm.calls_for("Research Analyst")[n_before:]
    assert "The Board commented on task" in last_user_text(calls[0])
    comments = (await client.get(f"/api/tasks/{task_id}")).json()["comment_list"]
    assert [c["author"] for c in comments] == [admin.name, "Research Analyst"]

    # Kanban move + filters.
    r = await client.patch(f"/api/tasks/{task_id}", json={"status": "done"}, headers=ORIGIN)
    assert r.json()["status"] == "done"
    assert [x["id"] for x in (await client.get("/api/tasks?status=done")).json()] == [task_id]


async def test_idle_run_is_skipped_without_llm_call(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    hunter = await _agent(db, "Lead Hunter")
    run_id = await queue.enqueue_run(hunter.id, "heartbeat")
    await queue.wait_idle()
    run = await db.get(Run, run_id)
    await db.refresh(run)
    assert run.status == RunStatus.skipped and llm.calls == []


async def test_agents_can_only_assign_down_their_reporting_line(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    analyst = await _agent(db, "Research Analyst")
    analyst.tools = [*analyst.tools, "task_create"]  # even with the tool, the reporting line limits whom it can assign
    db.add(Task(title="Help", created_by="user:1", assignee_agent_id=analyst.id, status=TaskStatus.todo))
    await db.commit()
    llm.script_for("Research Analyst",
                   reply(tool("task_create", {"title": "Find leads", "description": "x", "assignee": "Lead Hunter"})),
                   reply(text("I can't assign that.")))  # fmt: skip
    from app.services.agents import notify

    await notify(db, analyst.id, InboxKind.task_assigned, "New task #1", ref_id=1)
    await queue.commit_and_wake(db)
    await queue.wait_idle()
    result = llm.calls_for("Research Analyst")[1]["messages"][-1]["content"][0]
    assert result["is_error"] and "only assign work to agents who report to you" in result["content"]


async def test_forgotten_task_update_files_answer_and_notifies_creator(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    chief, analyst = await _agent(db, "Chief"), await _agent(db, "Research Analyst")
    from app.runtime.queue import commit_and_wake
    from app.services import tasks as task_svc

    llm.script_for("Research Analyst", reply(text("Top 3 competitors: A, B, C.")))
    llm.respond_as("Chief", lambda kw: reply(text("Noted.")))
    task = await task_svc.create_task(db, title="List competitors", created_by=f"agent:{chief.id}", assignee_id=analyst.id)
    await commit_and_wake(db)
    await queue.wait_idle()
    await db.refresh(task)
    assert task.status == TaskStatus.review and task.result_summary == "Top 3 competitors: A, B, C."
    chief_inbox = (await db.execute(select(InboxItem).where(InboxItem.agent_id == chief.id))).scalars().all()
    assert any("is ready for your review" in i.body for i in chief_inbox)


async def test_failed_run_comments_and_keeps_task_open(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    analyst = await _agent(db, "Research Analyst")
    analyst.monthly_budget_usd = 0.0001
    from app.models import LLMUsage
    from app.runtime.queue import commit_and_wake
    from app.services import tasks as task_svc

    db.add(LLMUsage(agent_id=analyst.id, model="x", cost_usd=1.0))
    task = await task_svc.create_task(db, title="Anything", created_by="user:1", assignee_id=analyst.id)
    await commit_and_wake(db)
    await queue.wait_idle()
    await db.refresh(task)
    run = (await db.execute(select(Run).where(Run.task_id == task.id))).scalars().one()
    assert run.status == RunStatus.failed and "budget" in (run.error or "")
    assert task.status == TaskStatus.in_progress
    assert llm.calls == []


async def test_runs_per_hour_cap(company: None, db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "max_runs_per_hour", 2)
    hunter = await _agent(db, "Lead Hunter")
    ids = [await queue.enqueue_run(hunter.id, trigger) for trigger in ("manual", "duty", "heartbeat", "inbox")]
    await queue.wait_idle()
    assert sum(1 for i in ids if i is not None) == 2


async def test_goals_and_deliverable_downloads(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    g = (await client.post("/api/goals", json={"title": "Grow textile revenue"}, headers=ORIGIN)).json()
    p = (await client.post("/api/goals", json={"title": "WhatsApp bot pilot", "kind": "project", "parent_id": g["id"]}, headers=ORIGIN)).json()
    t = (await client.post("/api/tasks", json={"title": "Pick 5 pilot clients", "goal_id": p["id"]}, headers=ORIGIN)).json()
    assert t["status"] == "backlog"
    assert [c["title"] for c in t["goal_chain"]][1:] == ["Grow textile revenue", "WhatsApp bot pilot"]
    goals = {x["title"]: x for x in (await client.get("/api/goals")).json()}
    assert goals["WhatsApp bot pilot"]["open_tasks"] == 1 and goals["WhatsApp bot pilot"]["parent_id"] == g["id"]

    db.add(Deliverable(title="Leads", kind="dataset", content="company,city\nKiran Gems,Surat\n"))
    db.add(Deliverable(title="Proposal", kind="markdown", content="# Proposal\n\n- **Scope**: bot\n\n| a | b |\n|---|---|\n| 1 | 2 |"))
    await db.commit()
    xlsx = await client.get("/api/deliverables/1/download?format=xlsx")
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    docx = await client.get("/api/deliverables/2/download?format=docx")
    assert docx.status_code == 200 and docx.content[:2] == b"PK" and 'filename="Proposal.docx"' in docx.headers["content-disposition"]
    assert (await client.get("/api/deliverables/2/download?format=xlsx")).status_code == 400
    assert (await client.get("/api/deliverables/2")).json()["content"].startswith("# Proposal")


async def test_ask_board_posts_question_to_updates_chat(company: None, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    hunter = await _agent(db, "Lead Hunter")
    llm.script_for("Lead Hunter", reply(tool("ask_board", {"question": "Should I include Ahmedabad?"})), reply(text("Asked.")))
    await queue.enqueue_run(hunter.id, "duty", note="Morning lead hunt")
    await queue.wait_idle()
    msg = (await db.execute(select(Message).where(Message.role == "assistant"))).scalars().one()
    assert "Should I include Ahmedabad?" in msg.content and msg.cards[0]["kind"] == "question"
