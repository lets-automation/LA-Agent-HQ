"""Chat projects (folders with instructions), pin/archive/search, and agents answering direct requests."""

from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, Conversation, User
from tests.conftest import login
from tests.fakes import FakeAnthropic, reply, text
from tests.test_chat import ORIGIN


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def test_project_instructions_reach_the_agent_and_chats_move(company: None, db: AsyncSession, client: httpx.AsyncClient,
                                                                   admin: User, staff: User, llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    writer = await _agent(db, "Sales Writer")
    p = (await client.post("/api/projects", json={"name": "Diamond outreach", "emoji": "💎", "color": "blue",
                                                  "instructions": "Always write in Gujarati. Sign as Vraj.",
                                                  "default_agent_id": writer.id}, headers=ORIGIN)).json()  # fmt: skip
    assert p["name"] == "Diamond outreach" and p["default_agent_name"] == "Sales Writer" and p["chats"] == 0

    conv = (await client.post("/api/conversations", json={"project_id": p["id"]}, headers=ORIGIN)).json()
    assert conv["project_id"] == p["id"] and conv["agent_name"] == "Sales Writer"  # project's default agent
    llm.respond_as("Sales Writer", lambda kw: reply(text("કેમ છો?")))
    llm.script(reply(text("Greeting")))
    await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "Draft a hello"}, headers=ORIGIN)
    system = llm.calls_for("Sales Writer")[0]["system"][1]["text"]
    assert "## Project: 💎 Diamond outreach" in system and "Always write in Gujarati" in system

    # A chat outside the project: no project text; then move it in, pin it, search it, archive it.
    other = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    assert other["project_id"] is None and other["agent_name"] == "Chief"
    r = (await client.patch(f"/api/conversations/{other['id']}", json={"project_id": p["id"], "pinned": True}, headers=ORIGIN)).json()
    assert r["project_id"] == p["id"] and r["pinned"] is True and r["title"] == "New chat"
    detail = (await client.get(f"/api/projects/{p['id']}")).json()
    assert detail["chats"] == 2 and detail["conversations"][0]["id"] == other["id"]  # pinned first

    found = (await client.get("/api/conversations", params={"q": "draft a HELLO"})).json()  # message text, any case
    assert [c["id"] for c in found] == [conv["id"]]

    r = (await client.patch(f"/api/conversations/{other['id']}", json={"archived": True}, headers=ORIGIN)).json()
    assert r["archived"] is True and r["pinned"] is False
    assert other["id"] not in [c["id"] for c in (await client.get("/api/conversations")).json()]
    assert [c["id"] for c in (await client.get("/api/conversations", params={"archived": True})).json()] == [other["id"]]
    await client.patch(f"/api/conversations/{other['id']}", json={"project_id": None, "archived": False}, headers=ORIGIN)

    # Projects are private: another person can't see, use or move chats into them.
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, staff.email)
    assert (await client.get("/api/projects")).json() == []
    assert (await client.get(f"/api/projects/{p['id']}")).status_code == 404
    mine = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    assert (await client.patch(f"/api/conversations/{mine['id']}", json={"project_id": p["id"]}, headers=ORIGIN)).status_code == 404
    assert (await client.post("/api/conversations", json={"project_id": p["id"]}, headers=ORIGIN)).status_code == 404

    # Deleting a project keeps its chats (they move back to Recent) unless asked to delete them too.
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, admin.email)
    assert (await client.delete(f"/api/projects/{p['id']}", headers=ORIGIN)).status_code == 204
    kept = await db.get(Conversation, conv["id"])
    await db.refresh(kept)
    assert kept is not None and kept.project_id is None


async def test_project_validation(company: None, client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    assert (await client.post("/api/projects", json={"name": ""}, headers=ORIGIN)).status_code == 422
    assert (await client.post("/api/projects", json={"name": "X", "color": "pink"}, headers=ORIGIN)).status_code == 422
    assert (await client.post("/api/projects", json={"name": "X", "default_agent_id": 9999}, headers=ORIGIN)).status_code == 422
    p = (await client.post("/api/projects", json={"name": "Temp"}, headers=ORIGIN)).json()
    c = (await client.post("/api/conversations", json={"project_id": p["id"]}, headers=ORIGIN)).json()
    assert (await client.delete(f"/api/projects/{p['id']}", params={"delete_chats": True}, headers=ORIGIN)).status_code == 204
    assert (await client.get(f"/api/conversations/{c['id']}")).status_code == 404


async def test_every_agent_is_told_to_answer_direct_requests(company: None, client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                             llm: FakeAnthropic) -> None:  # fmt: skip
    """Regression: a role-locked agent (LinkedIn Scout) refused 'give me one post idea' because its searches found no
    verified post. The house rules must tell every agent to answer the direct request and deliver ideas anyway."""
    await login(client, admin.email)
    analyst = await _agent(db, "Research Analyst")
    conv = (await client.post("/api/conversations", json={"agent_id": analyst.id}, headers=ORIGIN)).json()
    llm.respond_as("Research Analyst", lambda kw: reply(text("Idea: …")))
    llm.script(reply(text("Post idea")))
    await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "Give me one Grok post idea"}, headers=ORIGIN)
    stable, volatile = (b["text"] for b in llm.calls_for("Research Analyst")[0]["system"])
    assert "do what they asked, even if it is outside your" in stable
    assert "Ideas, drafts, plans, outlines and opinions are your own work" in stable
    assert "Never end a reply with only" in stable
    assert "Their latest message is your task for this turn" in volatile
