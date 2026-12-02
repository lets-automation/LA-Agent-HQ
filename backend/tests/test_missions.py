"""Missions: one request → the Chief plans steps → specialists work in parallel / in order (and a new hire joins)
→ the Chief combines the results → the final answer appears in the same chat."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, HireRequest, InboxItem, Message, Mission, Task, TaskStatus, User
from app.runtime import queue
from app.runtime.executor import execute_tool
from app.tools.base import ToolContext
from tests.conftest import login
from tests.fakes import FakeAnthropic, last_user_text, reply, text, tool
from tests.test_chat import ORIGIN

HIRE = {"name": "Video Editor", "title": "Video Editor", "role_description": "Short promo video scripts.",
        "system_prompt": "You write short, punchy promo video scripts for Gujarati businesses.", "tools": ["task_update", "knowledge_search"],
        "reason": "Nobody on the team writes video scripts."}  # fmt: skip


def _plan(hire_id: int) -> dict[str, Any]:
    return {"title": "WhatsApp bot launch", "brief": "Launch our WhatsApp ordering bot: research competitors, find leads, write a post and a video script.",
            "steps": [
                {"title": "Research competitors", "description": "Top 3 competitors with prices.", "agent": "Research Analyst"},
                {"title": "Find 5 leads", "description": "Surat jewellers with public numbers.", "agent": "Lead Hunter"},
                {"title": "LinkedIn post", "description": "Post using the research.", "agent": "Content Marketer", "depends_on": [1]},
                {"title": "Promo video script", "description": "30-second script.", "hire_request_id": hire_id, "depends_on": [1]},
            ]}  # fmt: skip


def _final(answer: str) -> Any:
    """The Chief: the combined answer when asked to combine a mission, a short note for anything else (inbox)."""

    def respond(kw: dict[str, Any]) -> dict[str, Any]:
        return reply(text(answer if "Your team finished the mission" in last_user_text(kw) else "Noted."))

    return respond


async def _chat(client: httpx.AsyncClient, content: str) -> int:
    conv = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    async with client.stream("POST", f"/api/conversations/{conv['id']}/messages", json={"content": content}, headers=ORIGIN) as r:
        async for _ in r.aiter_lines():
            pass
    return conv["id"]


async def test_mission_runs_parallel_waits_hires_and_posts_one_final_answer(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                                            admin: User, llm: FakeAnthropic) -> None:  # fmt: skip
    llm.script_for("Chief",
                   reply(tool("hire_agent", HIRE)),
                   reply(tool("mission_start", _plan(1))),
                   reply(text("On it: research and lead hunting have started; the post and video follow.")))  # fmt: skip
    llm.script_for("Research Analyst", reply(text("Competitors: WATI (Rs 2,500/mo), Interakt, AiSensy.")))
    llm.script_for("Lead Hunter", reply(text("5 leads: Kiran Gems, Shree Jewels, …")))
    llm.script_for("Content Marketer", reply(text("LinkedIn post: Unlike WATI at Rs 2,500/mo, our bot…")))
    llm.script_for("Video Editor", reply(text("Video script: 0-5s hook…")))
    llm.respond_as("Chief", _final("# WhatsApp bot launch plan\n\nCompetitors, 5 leads, the post and the video script, ready."))

    await login(client, admin.email)
    conv_id = await _chat(client, "Launch our WhatsApp bot: research, leads, a LinkedIn post and a video script.")
    mission = (await db.execute(select(Mission))).scalars().one()
    steps = (await client.get(f"/api/missions/{mission.id}")).json()["steps"]
    assert [s["n"] for s in steps] == [1, 2, 3, 4]
    assert steps[3]["state"] == "waiting_hire" and steps[3]["agent"] is None and steps[2]["depends_on"] == [1]

    await queue.wait_idle()  # steps 1 and 2 run in parallel; step 3 starts when 1 is finished
    content_brief = last_user_text(llm.calls_for("Content Marketer")[0])
    assert "Competitors: WATI (Rs 2,500/mo)" in content_brief and 'mission "WhatsApp bot launch"' in content_brief
    data = (await client.get(f"/api/missions/{mission.id}")).json()
    assert [s["state"] for s in data["steps"]] == ["done", "done", "done", "waiting_hire"] and data["status"] == "running"
    assert len(llm.calls_for("Chief")) == 3  # nobody woke the Chief per step: it only combines at the end

    hire = (await db.execute(select(HireRequest))).scalars().one()
    r = await client.post(f"/api/hires/{hire.id}/approve", json={}, headers=ORIGIN)
    assert r.status_code == 200, r.text
    await queue.wait_idle()  # the new hire does step 4, then the Chief combines everything

    data = (await client.get(f"/api/missions/{mission.id}")).json()
    assert data["status"] == "done" and data["progress"] == {"done": 4, "total": 4}
    assert data["steps"][3]["agent"]["name"] == "Video Editor"
    assert data["final_output"].startswith("# WhatsApp bot launch plan")
    combine_prompt = last_user_text(llm.calls_for("Chief")[-1])
    for piece in ("Competitors: WATI", "5 leads: Kiran Gems", "LinkedIn post:", "Video script:"):
        assert piece in combine_prompt
    combine_tools = {t["name"] for t in llm.calls_for("Chief")[-1]["tools"]}
    assert "mission_start" not in combine_tools and "hire_agent" not in combine_tools  # combine can't start new work

    final = (await db.execute(select(Message).where(Message.conversation_id == conv_id).order_by(Message.id.desc()))).scalars().first()
    assert final.role == "assistant" and final.content.startswith("# WhatsApp bot launch plan")
    assert final.cards == [{"kind": "mission", "mission_id": mission.id, "title": "WhatsApp bot launch"}]


async def test_bad_plans_are_refused_and_rejected_hires_still_finish(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                                     admin: User, llm: FakeAnthropic) -> None:  # fmt: skip
    chief = (await db.execute(select(Agent).where(Agent.name == "Chief"))).scalars().one()
    ctx = ToolContext(agent_id=chief.id)
    out, is_error, _ = await execute_tool(ctx, "mission_start", {"title": "x", "brief": "y", "steps": [{"title": "a", "description": "b", "agent": "Nobody"}]})
    assert is_error and "no agent called" in out
    out, is_error, _ = await execute_tool(ctx, "mission_start", {"title": "x", "brief": "y", "steps": [
        {"title": "a", "description": "b", "agent": "Research Analyst", "depends_on": [1]}]})  # fmt: skip
    assert is_error and "earlier steps" in out
    hunter = (await db.execute(select(Agent).where(Agent.name == "Lead Hunter"))).scalars().one()
    out, is_error, _ = await execute_tool(ToolContext(agent_id=hunter.id), "mission_start", {"title": "x", "brief": "y", "steps": []})
    assert is_error and "not allowed" in out  # only the Chief leads missions

    out, _, _ = await execute_tool(ctx, "hire_agent", HIRE)
    llm.script_for("Research Analyst", reply(text("Research done.")))
    llm.respond_as("Chief", _final("Here is what we have; the video needs a hire you declined."))
    out, is_error, _ = await execute_tool(ctx, "mission_start", {"title": "Launch", "brief": "Do it", "steps": [
        {"title": "Research", "description": "r", "agent": "Research Analyst"},
        {"title": "Video", "description": "v", "hire_request_id": 1},
        {"title": "Edit video", "description": "e", "agent": "Content Marketer", "depends_on": [2]}]})  # fmt: skip
    assert not is_error, out
    await queue.wait_idle()
    await login(client, admin.email)
    await client.post("/api/hires/1/reject", json={"comment": "Not now"}, headers=ORIGIN)
    await queue.wait_idle()
    m = (await db.execute(select(Mission))).scalars().one()
    await db.refresh(m)
    assert m.status == "done" and "declined" in m.final_output  # the blocked chain didn't stall the mission
    states = [t.status for t in (await db.execute(select(Task).order_by(Task.id))).scalars()]
    assert states == [TaskStatus.done, TaskStatus.blocked, TaskStatus.backlog]


async def test_team_message_and_cancel(company: None, db: AsyncSession, client: httpx.AsyncClient, admin: User, llm: FakeAnthropic) -> None:
    writer = (await db.execute(select(Agent).where(Agent.name == "Sales Writer"))).scalars().one()
    analyst = (await db.execute(select(Agent).where(Agent.name == "Research Analyst"))).scalars().one()
    _out, is_error, _ = await execute_tool(ToolContext(agent_id=writer.id), "team_message", {"to": "Research Analyst", "message": "Need WATI's prices"})
    assert not is_error
    item = (await db.execute(select(InboxItem).where(InboxItem.agent_id == analyst.id))).scalars().first()
    assert item.body == "Message from Sales Writer: Need WATI's prices"
    await queue.wait_idle()

    chief = (await db.execute(select(Agent).where(Agent.name == "Chief"))).scalars().one()
    llm.script_for("Content Marketer", reply(text("…")))
    await execute_tool(ToolContext(agent_id=chief.id), "mission_start", {"title": "Big job", "brief": "b", "steps": [
        {"title": "A", "description": "a", "agent": "Research Analyst"}, {"title": "B", "description": "b", "agent": "Content Marketer", "depends_on": [1]}]})  # fmt: skip
    m = (await db.execute(select(Mission))).scalars().one()
    await login(client, admin.email)
    r = (await client.post(f"/api/missions/{m.id}/cancel", headers=ORIGIN)).json()
    assert r["status"] == "cancelled" and {s["state"] for s in r["steps"]} <= {"blocked", "reviewing", "done", "in_progress"}
    assert (await client.post(f"/api/missions/{m.id}/cancel", headers=ORIGIN)).status_code == 409
    assert len((await client.get("/api/missions")).json()) == 1


async def test_review_gate_sends_weak_work_back_before_dependents_start(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    chief = (await db.execute(select(Agent).where(Agent.name == "Chief"))).scalars().one()
    llm.script_for("Research Analyst", reply(text("Some companies.")), reply(text("WATI Rs 2,500/mo; Interakt Rs 2,700/mo; AiSensy Rs 1,999/mo.")))
    llm.script_for("Content Marketer", reply(text("Post comparing WATI, Interakt and AiSensy prices.")))
    llm.respond_as("Chief", _final("Final: prices compared, post ready."))
    # Reviewer verdicts (shared script): round 1 → send back; round 2 → accept; Content Marketer's step → accept.
    llm.script(reply(text('{"ok": false, "feedback": "Name the 3 competitors and give their monthly prices."}')),
               reply(text('{"ok": true, "feedback": "Specific and complete."}')),
               reply(text('{"ok": true, "feedback": "Good."}')))  # fmt: skip
    out, is_error, _ = await execute_tool(ToolContext(agent_id=chief.id), "mission_start", {"title": "Pricing post", "brief": "Compare prices, then post.", "steps": [
        {"title": "Competitor prices", "description": "3 competitors with monthly prices.", "agent": "Research Analyst"},
        {"title": "Post", "description": "LinkedIn post using the prices.", "agent": "Content Marketer", "depends_on": [1]}]})  # fmt: skip
    assert not is_error, out
    await queue.wait_idle()

    analyst_calls = llm.calls_for("Research Analyst")
    assert len(analyst_calls) == 2 and "Name the 3 competitors" in last_user_text(analyst_calls[1])  # the fix request is in the brief
    marketer_brief = last_user_text(llm.calls_for("Content Marketer")[0])
    assert "WATI Rs 2,500/mo" in marketer_brief and "Some companies." not in marketer_brief  # built on the fixed result only
    m = (await db.execute(select(Mission))).scalars().one()
    await db.refresh(m)
    assert m.status == "done" and m.final_output == "Final: prices compared, post ready."
    first = (await db.execute(select(Task).order_by(Task.id))).scalars().first()
    assert m.reviews[str(first.id)]["attempts"] == 1
