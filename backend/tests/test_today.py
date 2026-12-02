"""Today (home page): needs you, working now, later today, delivered, team; private chats stay private."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.today import _duty_name, _later_today
from app.db.base import utcnow
from app.models import (
    Agent,
    AgentStatus,
    Approval,
    Conversation,
    Deliverable,
    DeliverableKind,
    Message,
    Routine,
    Run,
    RunStatus,
    Task,
    TaskStatus,
    User,
)
from app.tools.tasks import QUESTION_PREFIX
from tests.conftest import login
from tests.test_chat import ORIGIN

IST = ZoneInfo("Asia/Kolkata")


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def test_today_brings_together_what_needs_you_and_what_is_happening(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                                         admin: User, staff: User) -> None:  # fmt: skip
    writer, ops, hunter, analyst = [await _agent(db, n) for n in ("Sales Writer", "Ops Reporter", "Lead Hunter", "Research Analyst")]
    db.add(Approval(agent_id=writer.id, action_type="send_whatsapp", payload_json={"to": "Mantra Diamond", "text": "Hi"},
                    preview="WhatsApp to Mantra Diamond: Hi"))  # fmt: skip
    db.add(Run(agent_id=ops.id, trigger="duty", status=RunStatus.failed, note="Daily report: sum up the day", error="Plan limit reached."))
    task = Task(title="Find textile companies in Surat", created_by=f"user:{admin.id}", assignee_agent_id=hunter.id, status=TaskStatus.in_progress)
    review = Task(title="Top 10 diamond companies", created_by=f"user:{admin.id}", assignee_agent_id=analyst.id, status=TaskStatus.review)
    agent_review = Task(title="Internal draft", created_by=f"agent:{writer.id}", assignee_agent_id=analyst.id, status=TaskStatus.review)
    db.add_all([task, review, agent_review])
    await db.flush()
    db.add(Run(agent_id=hunter.id, trigger="task", task_id=task.id, status=RunStatus.running, started_at=utcnow(),
               steps_json=[{"tool": "web_search"}, {"tool": "fetch_page"}, {"tool": "lead_create"}]))  # fmt: skip
    db.add(Deliverable(task_id=review.id, agent_id=analyst.id, kind=DeliverableKind.markdown, title="Diamond companies", content="# List"))
    db.add(Deliverable(agent_id=analyst.id, kind=DeliverableKind.markdown, title="Old report", content="x",
                       created_at=utcnow() - timedelta(days=4)))  # fmt: skip

    # Questions in the admin's own chats: one still open, one already answered. One in the staff member's chat.
    mine = Conversation(user_id=admin.id, agent_id=writer.id, title="Board")
    theirs = Conversation(user_id=staff.id, agent_id=writer.id, title="Board")
    db.add_all([mine, theirs])
    await db.flush()
    card = {"kind": "question", "question": "Which price list should I send?", "agent": writer.name}
    db.add(Message(conversation_id=mine.id, role="assistant", content=f"{QUESTION_PREFIX} Old question?",
                   cards=[{"kind": "question", "question": "Old question?", "agent": writer.name}]))  # fmt: skip
    db.add(Message(conversation_id=mine.id, role="user", content="Use the 2026 list."))
    await db.flush()
    db.add(Message(conversation_id=mine.id, role="assistant", content=f"{QUESTION_PREFIX} {card['question']}", cards=[card]))
    db.add(
        Message(conversation_id=theirs.id, role="assistant", content=f"{QUESTION_PREFIX} Staff only?", cards=[{**card, "question": "Staff only?"}])
    )
    # Someone else's private chat being answered right now: visible as work, not its content.
    db.add(Run(agent_id=writer.id, trigger="chat", conversation_id=theirs.id, status=RunStatus.running, started_at=utcnow(),
               steps_json=[{"tool": "secret_lookup"}]))  # fmt: skip
    await db.commit()

    await login(client, admin.email)
    t = (await client.get("/api/today")).json()
    need = t["needs_you"]
    assert [a["action_type"] for a in need["approvals"]] == ["send_whatsapp"] and need["approvals_total"] == 1
    assert [r["title"] for r in need["review"]] == ["Top 10 diamond companies"] and need["review_total"] == 1
    assert [q["question"] for q in need["questions"]] == ["Which price list should I send?"]
    assert need["questions"][0]["agent_name"] == "Sales Writer" and need["questions"][0]["conversation_id"] == mine.id
    assert [r["agent"] for r in need["problems"]["failed_runs"]] == ["Ops Reporter"]
    assert t["counts"]["needs_you"] == 1 + 1 + 1 + need["problems"]["total"] and need["problems"]["total"] == 1

    by_agent = {w["agent_name"]: w for w in t["working"]}
    assert by_agent["Lead Hunter"]["label"] == "Find textile companies in Surat" and by_agent["Lead Hunter"]["steps"] == 3
    private = by_agent["Sales Writer"]
    assert private["label"] == "Answering someone's private chat" and private["conversation_id"] is None and private["steps"] == 0

    assert [d["title"] for d in t["delivered"]] == ["Diamond companies"] and t["delivered"][0]["task_status"] == "review"
    assert t["counts"]["delivered"] == 1

    team = {m["name"]: m for m in t["team"]}
    assert team["Lead Hunter"]["state"] == "working" and team["Lead Hunter"]["doing"] == "Find textile companies in Surat"
    assert team["Ops Reporter"]["state"] == "failed"
    assert team["Research Analyst"]["state"] == "idle"
    assert team["Sales Writer"]["state"] == "working"  # busy with the private chat; still counts what waits on you
    assert team["Sales Writer"]["waiting_on_you"] == 2  # the approval + the open question
    assert t["spend"]["engine"] == "API key" and t["spend"]["limit"] >= 0

    # The staff member sees their own question, not the admin's.
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, staff.email)
    t2 = (await client.get("/api/today")).json()
    assert [q["question"] for q in t2["needs_you"]["questions"]] == ["Staff only?"]
    assert {w["label"] for w in t2["working"]} >= {"Answering a chat"}  # their own chat run is theirs to see


async def test_today_needs_a_login(client: httpx.AsyncClient, company: None) -> None:
    assert (await client.get("/api/today")).status_code == 401


async def test_later_today_lists_scheduled_work_until_midnight(company: None, db: AsyncSession) -> None:
    ops, scout, writer = [await _agent(db, n) for n in ("Ops Reporter", "Content Marketer", "Sales Writer")]
    ops.duties = [{"name": "Daily report", "cron": "30 20 * * *", "instruction": "Sum up"},
                  {"name": "Broken", "cron": "not a cron", "instruction": "x"},
                  {"name": "Early tomorrow", "cron": "0 6 * * *", "instruction": "x"}]  # fmt: skip
    ops.heartbeat_cron, ops.heartbeat_checklist = "0 */2 * * *", "Check the inbox"
    scout.duties = [{"name": "Paused duty", "cron": "0 12 * * *", "instruction": "x"}]
    scout.status = AgentStatus.paused
    writer.duties, writer.heartbeat_checklist = [], ""
    db.add(Routine(name="Weekly pipeline", instruction="Review", agent_id=writer.id, cron="0 18 * * *"))
    db.add(Routine(name="Off routine", instruction="x", agent_id=writer.id, cron="0 19 * * *", enabled=False))
    await db.commit()

    agents = {a.id: a for a in (await db.execute(select(Agent))).scalars()}
    for a in agents.values():  # only the agents set up above have schedules in this test
        if a.id not in (ops.id, scout.id, writer.id):
            a.duties, a.heartbeat_checklist = [], ""
    now = datetime(2026, 12, 2, 16, 45, tzinfo=IST)
    items = await _later_today(db, agents, now, datetime(2026, 12, 3, tzinfo=IST))
    got = [(i["at"][11:16], i["label"], i["agent_name"]) for i in items if i["agent_name"] in ("Ops Reporter", "Content Marketer", "Sales Writer")]
    # The next firing of each schedule, in time order. Not listed: a paused agent's duty, an invalid cron, tomorrow's
    # 06:00 duty, a turned-off routine.
    assert got == [("18:00", "Heartbeat checklist", "Ops Reporter"), ("18:00", "Routine: Weekly pipeline", "Sales Writer"),
                   ("20:30", "Daily report", "Ops Reporter")]  # fmt: skip
    assert items[0]["at"] == "2026-12-02T18:00:00+05:30" and items[0]["kind"] == "checklist"


def test_duty_names_are_short_and_plain() -> None:
    assert _duty_name("Weekly scan: look at competitor sites") == "Weekly scan"
    assert _duty_name("Heartbeat checklist (go through each item; act or note why not):\n- inbox") == "Heartbeat checklist"
    assert _duty_name("") == "Scheduled duty"
