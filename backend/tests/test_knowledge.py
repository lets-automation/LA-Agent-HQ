"""Phase 5: knowledge base (chunk, index, search, cite) and memory (company/agent notes, lessons learned)."""

from __future__ import annotations

import io
import re
from typing import Any

import docx
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, Deliverable, KnowledgeChunk, KnowledgeDoc, Memory, MemoryScope, Task, TaskStatus, User
from app.rag import store
from app.runtime import queue
from tests.conftest import login
from tests.fakes import FakeAnthropic, is_tool_result_turn, last_user_text, reply, text, tool
from tests.pdf import make_pdf
from tests.test_chat import ORIGIN

PRICING = "Pricing 2026\n\nWhatsApp chatbot: Rs 40,000 setup plus Rs 3,000 per month.\n\nDocument automation: from Rs 75,000."


def case_study_docx() -> bytes:
    d = docx.Document()
    d.add_paragraph("Case study: a Surat diamond polishing unit cut invoice processing time by 70 percent using OCR automation.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def _agent(db: AsyncSession, name: str) -> Agent:
    return (await db.execute(select(Agent).where(Agent.name == name))).scalars().one()


async def _upload(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    files = [
        ("files", ("pricing.md", PRICING.encode(), "text/markdown")),
        ("files", ("diamond-case-study.docx", case_study_docx(), "application/octet-stream")),
        ("files", ("services.pdf", make_pdf("We build WhatsApp chatbots for textile traders in Surat"), "application/pdf")),
    ]
    r = await client.post("/api/knowledge", files=files, headers=ORIGIN)
    assert r.status_code == 201, r.text
    await queue.wait_idle()
    return (await client.get("/api/knowledge")).json()


# --- chunking (ported from la-agent-office) ------------------------------------------------------------------------


def test_chunk_text_respects_size_and_keeps_everything() -> None:
    text_ = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(20))
    chunks = store.chunk_text(text_, size=500, overlap=50)
    assert len(chunks) > 3
    assert all(len(c) <= 500 + 50 + 2 for c in chunks)
    for i in range(20):
        assert any(f"Paragraph {i} " in c for c in chunks)


def test_chunk_text_empty() -> None:
    assert store.chunk_text("   \n\n ") == []


# --- knowledge base --------------------------------------------------------------------------------------------------


async def test_upload_index_search_delete(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    docs = await _upload(client)
    assert {d["filename"]: d["status"] for d in docs} == {"pricing.md": "ready", "diamond-case-study.docx": "ready", "services.pdf": "ready"}
    assert all(d["chunk_count"] >= 1 and d["embedder"] == "hash" and not d["stale"] for d in docs)

    hits = (await client.get("/api/knowledge/search", params={"q": "whatsapp chatbot setup per month"})).json()
    assert hits[0]["title"] == "pricing"
    hits = (await client.get("/api/knowledge/search", params={"q": "diamond invoice OCR"})).json()
    assert hits[0]["title"] == "diamond case study"

    pricing = next(d for d in docs if d["filename"] == "pricing.md")
    assert (await client.get(f"/api/knowledge/{pricing['id']}/download")).content == PRICING.encode()
    assert (await client.delete(f"/api/knowledge/{pricing['id']}", headers=ORIGIN)).status_code == 204
    assert (await db.execute(select(KnowledgeChunk).where(KnowledgeChunk.doc_id == pricing["id"]))).first() is None


async def test_bad_uploads(client: httpx.AsyncClient, admin: User) -> None:
    await login(client, admin.email)
    r = await client.post("/api/knowledge", files=[("files", ("x.png", b"\x89PNG", "image/png"))], headers=ORIGIN)
    assert r.status_code == 400
    r = await client.post("/api/knowledge", files=[("files", ("scan.pdf", b"%PDF-1.4 garbage", "application/pdf"))], headers=ORIGIN)
    assert r.status_code == 201
    await queue.wait_idle()
    doc = (await client.get("/api/knowledge")).json()[0]
    assert doc["status"] == "failed" and "No text" in doc["error"]


async def test_sales_writer_cites_our_pricing_and_case_study(client: httpx.AsyncClient, admin: User, db: AsyncSession,
                                                             llm: FakeAnthropic) -> None:  # fmt: skip
    """Done-when: agents cite our own pricing/case studies in proposals."""
    await login(client, admin.email)
    await _upload(client)
    writer = await _agent(db, "Sales Writer")

    def sales_writer(kw: dict[str, Any]) -> dict[str, Any]:
        if not is_tool_result_turn(kw):
            return reply(tool("knowledge_search", {"query": "WhatsApp chatbot pricing"}),
                         tool("knowledge_search", {"query": "diamond case study results"}))
        results = [b["content"] for b in kw["messages"][-1]["content"]]
        assert "Rs 40,000 setup" in results[0] and "70 percent" in results[1]  # the tool gave it our real docs
        tid = int(re.search(r"Task #(\d+)", kw["messages"][0]["content"]).group(1))  # type: ignore[union-attr]
        if any(getattr(b, "name", None) == "save_deliverable" for b in kw["messages"][-2]["content"]):
            return reply(text("Proposal saved."))
        return reply(tool("save_deliverable", {
            "title": "Proposal: WhatsApp ordering bot for Kiran Gems", "task_id": tid,
            "content": "## Price\nRs 40,000 setup + Rs 3,000/month [source: pricing]\n\n## Proof\n"
                       "A Surat diamond unit cut invoice time by 70% [source: diamond case study]",
        }))  # fmt: skip

    llm.respond_as("Sales Writer", sales_writer)
    r = await client.post("/api/tasks", json={"title": "Proposal for Kiran Gems (WhatsApp ordering bot)", "assignee_id": writer.id}, headers=ORIGIN)
    await queue.wait_idle()
    proposal = (await db.execute(select(Deliverable).where(Deliverable.task_id == r.json()["id"]))).scalars().one()
    assert "[source: pricing]" in proposal.content and "[source: diamond case study]" in proposal.content
    search_result = llm.calls_for("Sales Writer")[1]["messages"][-1]["content"][0]["content"]
    assert "source: pricing" in search_result and "Cite sources" in search_result


# --- memory ------------------------------------------------------------------------------------------------------------


async def test_company_memory_reaches_every_agent(client: httpx.AsyncClient, admin: User, staff: User, db: AsyncSession,
                                                  llm: FakeAnthropic) -> None:  # fmt: skip
    await login(client, admin.email)
    r = await client.post("/api/memory", json={"scope": "company", "key": "Tone", "content": "Always reply in the client's language."}, headers=ORIGIN)
    assert r.status_code == 201
    note_id = r.json()["id"]
    r = await client.patch(f"/api/memory/{note_id}", json={"content": "Always reply in the client's language (Gujarati first)."}, headers=ORIGIN)
    assert "Gujarati first" in r.json()["content"]

    hunter = await _agent(db, "Lead Hunter")
    llm.script_for("Lead Hunter", reply(text("ok")))
    await queue.enqueue_run(hunter.id, "duty", note="Morning lead hunt: go")
    await queue.wait_idle()
    volatile = llm.calls_for("Lead Hunter")[0]["system"][1]["text"]
    assert "Company memory" in volatile and "Gujarati first" in volatile

    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, staff.email)
    assert (await client.get("/api/memory?scope=company")).json()[0]["key"] == "Tone"
    assert (await client.delete(f"/api/memory/{note_id}", headers=ORIGIN)).status_code == 403


async def test_agents_write_their_own_memory_only_chief_writes_company(company: None, db: AsyncSession, llm: FakeAnthropic) -> None:
    hunter, chief = await _agent(db, "Lead Hunter"), await _agent(db, "Chief")
    llm.script_for("Lead Hunter",
                   reply(tool("memory_write", {"key": "Kiran Gems", "content": "Prefers WhatsApp over email."}),
                         tool("memory_write", {"key": "Policy", "content": "x", "scope": "company"})),
                   reply(text("Saved.")))  # fmt: skip
    await queue.enqueue_run(hunter.id, "duty", note="d")
    await queue.wait_idle()
    results = llm.calls_for("Lead Hunter")[1]["messages"][-1]["content"]
    assert not results[0]["is_error"] and results[1]["is_error"] and "Only the Chief" in results[1]["content"]
    note = (await db.execute(select(Memory).where(Memory.agent_id == hunter.id))).scalars().one()
    assert (note.scope, note.source, note.content) == (MemoryScope.agent, "agent", "Prefers WhatsApp over email.")

    llm.script_for("Chief", reply(tool("memory_write", {"key": "ICP", "content": "20-500 staff.", "scope": "company"})), reply(text("ok")))
    await queue.enqueue_run(chief.id, "duty", note="d")
    await queue.wait_idle()
    assert (await db.execute(select(Memory).where(Memory.scope == MemoryScope.company))).scalars().one().key == "ICP"


async def test_lesson_learned_after_task_done(client: httpx.AsyncClient, admin: User, db: AsyncSession, llm: FakeAnthropic) -> None:
    await login(client, admin.email)
    analyst = await _agent(db, "Research Analyst")
    task = Task(title="Competitor scan", created_by="user:1", assignee_agent_id=analyst.id, status=TaskStatus.review,
                result_summary="Found 6 agencies; 2 undercut on price.")  # fmt: skip
    db.add(task)
    await db.commit()
    llm.script(reply(text("- The Board wants a pricing column for every competitor.")))
    await client.patch(f"/api/tasks/{task.id}", json={"status": "done"}, headers=ORIGIN)
    await queue.wait_idle()
    lesson = (await db.execute(select(Memory).where(Memory.source == "lesson"))).scalars().one()
    assert lesson.agent_id == analyst.id and lesson.task_id == task.id and "pricing column" in lesson.content
    assert "extract reusable lessons" in llm.calls[-1]["system"] and llm.calls[-1]["model"] == "claude-haiku-5-5"
    notes = (await client.get(f"/api/memory?scope=agent&agent_id={analyst.id}")).json()
    assert notes[0]["source"] == "lesson"

    # Done again later -> no second lesson; nothing reusable -> no note.
    await client.patch(f"/api/tasks/{task.id}", json={"status": "review"}, headers=ORIGIN)
    await client.patch(f"/api/tasks/{task.id}", json={"status": "done"}, headers=ORIGIN)
    other = Task(title="Typo fix", created_by="user:1", assignee_agent_id=analyst.id, status=TaskStatus.review)
    db.add(other)
    await db.commit()
    llm.script(reply(text("NONE")))
    await client.patch(f"/api/tasks/{other.id}", json={"status": "done"}, headers=ORIGIN)
    await queue.wait_idle()
    assert len((await db.execute(select(Memory).where(Memory.source == "lesson"))).scalars().all()) == 1


async def test_stale_index_flag_when_embedder_changes(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    await _upload(client)
    doc = (await db.execute(select(KnowledgeDoc))).scalars().first()
    doc.embedder = "e5"
    await db.commit()
    listed = {d["id"]: d for d in (await client.get("/api/knowledge")).json()}
    assert listed[doc.id]["stale"] is True
    r = await client.post(f"/api/knowledge/{doc.id}/reindex", headers=ORIGIN)
    assert r.status_code == 202
    await queue.wait_idle()
    assert {d["id"]: d for d in (await client.get("/api/knowledge")).json()}[doc.id]["stale"] is False
