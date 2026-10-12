"""Phase 7: Claude Code bridge — an approved coding task fires the routine and the session link lands on the task."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Agent, Approval, ApprovalStatus, Task, TaskComment, TaskStatus, User
from app.runtime import queue
from app.tools import claude_code
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text, tool
from tests.test_chat import ORIGIN

FIRE = "https://api.anthropic.com/v1/claude_code/routines/trig_01ABCDEFGHJKLMNOPQRSTUVW/fire"
SESSION = "https://claude.ai/code/session_01HJKLMNOPQRSTUVWXYZ"
BRIEF = "Repo la-crm. Add a /health endpoint returning {status: ok}. Acceptance: pytest passes and a test covers it."


@pytest.fixture()
def routine(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Configure the bridge and capture what would be sent to the routine endpoint."""
    sent: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.headers["authorization"] != "Bearer sk-ant-oat01-test":
            return httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "bad token"}})
        return httpx.Response(200, json={"type": "routine_fire", "claude_code_session_id": "session_01HJ", "claude_code_session_url": SESSION})

    real = httpx.AsyncClient
    monkeypatch.setattr(claude_code.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(get_settings(), "routine_fire_url", FIRE)
    monkeypatch.setattr(get_settings(), "routine_fire_token", "sk-ant-oat01-test")
    return sent


async def _tech_lead_delegates(db: AsyncSession, llm: FakeAnthropic) -> tuple[Task, Approval | None]:
    tech = (await db.execute(select(Agent).where(Agent.name == "Tech Lead"))).scalars().one()
    task = Task(title="Health endpoint for la-crm", created_by="user:1", assignee_agent_id=tech.id, status=TaskStatus.todo)
    db.add(task)
    await db.commit()
    llm.script_for("Tech Lead", reply(tool("delegate_to_claude_code", {"task_id": task.id, "instructions": BRIEF})), reply(text("Requested.")))
    await queue.enqueue_run(tech.id, "manual")
    await queue.wait_idle()
    return task, (await db.execute(select(Approval))).scalars().first()


async def test_approved_coding_task_opens_claude_code_session(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                              llm: FakeAnthropic, routine: list[httpx.Request]) -> None:  # fmt: skip
    task, approval = await _tech_lead_delegates(db, llm)
    assert approval is not None and approval.status == ApprovalStatus.pending and approval.action_type == "delegate_to_claude_code"
    assert routine == []  # nothing fired before the Board approves

    await login(client, admin.email)
    r = await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)
    assert r.json()["status"] == "executed" and SESSION in r.json()["result"]
    req = routine[0]
    assert str(req.url) == FIRE and req.method == "POST"
    assert req.headers["anthropic-version"] == "2023-06-01" and req.headers["authorization"] == "Bearer sk-ant-oat01-test"
    body = json.loads(req.read())
    assert set(body) == {"text"} and body["text"].startswith(f"Lets Automation task #{task.id}: Health endpoint") and BRIEF in body["text"]

    detail = (await client.get(f"/api/tasks/{task.id}")).json()
    assert detail["links"] == [{"label": "Claude Code session", "url": SESSION}]
    comment = (await db.execute(select(TaskComment).where(TaskComment.task_id == task.id))).scalars().one()
    assert SESSION in comment.body


async def test_bridge_not_configured_is_refused_up_front(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    _, approval = await _tech_lead_delegates(db, llm)
    assert approval is None
    result = llm.calls_for("Tech Lead")[1]["messages"][-1]["content"][0]
    assert result["is_error"] and "isn't set up" in result["content"]


async def test_rejected_token_fails_with_plain_message(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic,
                                                       routine: list[httpx.Request], monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    _, approval = await _tech_lead_delegates(db, llm)
    monkeypatch.setattr(get_settings(), "routine_fire_token", "sk-ant-oat01-revoked")
    await login(client, admin.email)
    r = await client.post(f"/api/approvals/{approval.id}/approve", json={}, headers=ORIGIN)
    assert r.json()["status"] == "failed" and "routine token was rejected" in r.json()["result"]
