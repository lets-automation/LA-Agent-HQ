"""Group C: agents propose skills (Board approves), search past work, heartbeat checklists."""

from __future__ import annotations

import json

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Agent,
    AgentRevision,
    Approval,
    ApprovalStatus,
    Conversation,
    Deliverable,
    DeliverableKind,
    Message,
    Run,
    RunStatus,
    Skill,
    Task,
    TaskStatus,
    User,
)
from app.runtime import queue, scheduler
from app.runtime.executor import execute_tool
from app.services import memory
from app.services import tasks as task_svc
from app.tools.base import ToolContext
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN
from tests.test_runtime import at


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def test_history_search_finds_past_chats_tasks_and_deliverables(company: None, db: AsyncSession, admin: User) -> None:
    chief, hunter = await _agent(db, "Chief"), await _agent(db, "Lead Hunter")
    conv = Conversation(user_id=admin.id, agent_id=chief.id, title="Kiran Gems call")
    db.add(conv)
    await db.flush()
    db.add(Message(conversation_id=conv.id, role="user", content="Kiran Gems wants WhatsApp ordering for their diamond exports, budget 2 lakh."))
    task = await task_svc.create_task(db, title="Research Kiran Gems", created_by="user:1", description="Who are they?")
    task.result_summary = "Kiran Gems: Surat diamond exporter, 500 staff."
    db.add(Deliverable(kind=DeliverableKind.markdown, title="Kiran Gems proposal", content="Proposal: WhatsApp ordering bot for Kiran Gems."))
    await db.commit()

    out, is_error, summary = await execute_tool(ToolContext(agent_id=chief.id, user_id=admin.id), "history_search", {"query": "Kiran Gems budget"})
    assert not is_error and summary == "Searched history: Kiran Gems budget"
    assert '[chat "Kiran Gems call"' in out and "budget 2 lakh" in out
    assert f"[task #{task.id}" in out and "Surat diamond exporter" in out and "Kiran Gems proposal" in out
    out, _, _ = await execute_tool(ToolContext(agent_id=hunter.id, user_id=admin.id), "history_search", {"query": "Kiran", "scope": "chats"})
    assert out.startswith("Nothing found")  # chats are only searchable by the agent they were with
    out, _, _ = await execute_tool(ToolContext(agent_id=chief.id), "history_search", {"query": "Kiran", "scope": "chats"})
    assert out.startswith("Nothing found")  # …and only by the person in that chat (background runs see no chats)
    out, is_error, _ = await execute_tool(ToolContext(agent_id=chief.id), "history_search", {"query": "a b"})
    assert is_error


async def test_agent_proposes_a_skill_and_the_board_approves(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User) -> None:
    writer = await _agent(db, "Sales Writer")
    args = {"name": "Jeweller follow-up", "description": "Second message to jewellers", "reason": "Worked on 3 leads this week",
            "instructions": "1. Mention their latest collection. 2. One line on order automation. 3. Ask for a 10-minute call."}  # fmt: skip
    out, is_error, _ = await execute_tool(ToolContext(agent_id=writer.id), "skill_propose", args)
    assert not is_error and "Submitted for the Board's approval" in out
    approval = (await db.execute(select(Approval))).scalars().one()
    assert approval.action_type == "skill_propose" and approval.preview.startswith("New skill proposed: Jeweller follow-up")
    assert (await db.execute(select(Skill))).first() is None  # nothing exists until approved

    await login(client, admin.email)
    r = (await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)).json()
    assert r["status"] == "executed" and "Sales Writer has it now" in r["result"]
    skill = (await db.execute(select(Skill))).scalars().one()
    await db.refresh(writer)
    assert writer.skills == [skill.id] and skill.created_by == f"agent:{writer.id}"
    rev = (await db.execute(select(AgentRevision).where(AgentRevision.agent_id == writer.id).order_by(AgentRevision.version.desc()))).scalars().first()
    assert rev.reason == "Learned skill Jeweller follow-up"
    out, is_error, _ = await execute_tool(ToolContext(agent_id=writer.id), "skill_propose", args)
    assert is_error and "already exists" in out


async def test_hard_tasks_lead_to_a_skill_suggestion_easy_ones_dont(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    hunter = await _agent(db, "Lead Hunter")
    hard = await task_svc.create_task(db, title="Find 20 Surat jewellers", created_by="user:1", description="Public numbers only.", assignee_id=hunter.id)
    hard.status, hard.result_summary = TaskStatus.done, "20 jewellers found via IBJA directory + Google Maps cross-check."
    db.add(Run(agent_id=hunter.id, trigger="inbox", status=RunStatus.succeeded, task_id=hard.id,
               steps_json=[{"tool": "web_search"}] * 5 + [{"tool": "leads_upsert"}] * 2))  # fmt: skip
    easy = await task_svc.create_task(db, title="Say hi", created_by="user:1", assignee_id=hunter.id)
    easy.status = TaskStatus.done
    db.add(Run(agent_id=hunter.id, trigger="inbox", status=RunStatus.succeeded, task_id=easy.id, steps_json=[{"tool": "task_update"}]))
    await db.commit()
    proposal = {"propose": True, "name": "Jeweller lead sourcing", "description": "Finding jewellers with public numbers",
                "instructions": "1. Search the IBJA member directory for the city. 2. Cross-check each on Google Maps. 3. Save with leads_upsert.",
                "reason": "Took 7 steps to work out"}  # fmt: skip
    llm.script(reply(text("NONE")), reply(text(json.dumps(proposal))))  # lesson, then the suggestion
    await memory.after_task_done(hard.id)
    approval = (await db.execute(select(Approval))).scalars().one()
    assert approval.action_type == "skill_propose" and approval.task_id == hard.id and approval.status == ApprovalStatus.pending
    assert approval.payload_json["name"] == "Jeweller lead sourcing" and approval.agent_id == hunter.id
    assert await memory.suggest_skill(hard.id) is False  # once per task

    calls = len(llm.calls)
    llm.script(reply(text("NONE")))
    await memory.after_task_done(easy.id)
    assert len(llm.calls) == calls + 1  # only the lesson call; no suggestion for a 1-step task


async def test_heartbeat_checklist_wakes_the_agent(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User, llm: FakeAnthropic) -> None:
    chief = await _agent(db, "Chief")
    assert await scheduler.tick(at(9)) == []  # 09:00: heartbeat due but nothing to do → no run
    await login(client, admin.email)
    r = await client.patch(f"/api/agents/{chief.id}", json={"heartbeat_checklist": "- Check Approvals older than a day\n- Nudge blocked tasks"}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["heartbeat_checklist"].startswith("- Check Approvals")
    llm.script_for("Chief", reply(text("Checked: nothing pending.")))
    queued = await scheduler.tick(at(11))
    await queue.wait_idle()
    assert len(queued) == 1
    run = await db.get(Run, queued[0])
    await db.refresh(run)
    assert run.trigger == "duty" and "Nudge blocked tasks" in run.note and run.status == RunStatus.succeeded
    assert (await db.execute(select(Task))).first() is None
