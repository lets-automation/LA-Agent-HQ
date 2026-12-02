"""Deep research mode: several researchers take different angles of one question in parallel, their findings are
compared (agreements, conflicts, gaps), and the lead writes one sourced report (deliverable + chat post).

Researchers run the research agent's real context with read-only tools only (web search/fetch, knowledge,
history), so nothing is sent or changed. Model calls go through the gateway as usual (budgets, engines, limits).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.llm import gateway
from app.llm.gateway import CallMeta, LLMError
from app.models import Agent, AgentStatus, Deliverable, DeliverableKind, ResearchJob
from app.runtime import events

log = logging.getLogger(__name__)

MAX_ANGLES = 4
PLAN_SYSTEM = (
    "Split a research question into 3 or 4 distinct angles that together cover it well (e.g. market size, "
    "competitors, customer needs, regulation, technology). Reply with a JSON list of short strings only."
)
COMPARE_SYSTEM = (
    "You compare research findings from several researchers. List briefly: 1) what they agree on, 2) where they "
    "conflict (with which source says what), 3) important gaps. Keep sources (URLs) next to facts. Plain markdown."
)


def _angles_from(text: str, question: str) -> list[str]:
    m = re.search(r"\[.*\]", text or "", re.DOTALL)
    try:
        items = json.loads(m.group(0)) if m else []
    except ValueError:
        items = []
    angles = [" ".join(str(a).split())[:160] for a in items if str(a).strip()][:MAX_ANGLES]
    return angles or [f"Overview: {question[:120]}", "Competitors and alternatives", "Numbers: sizes, prices, trends"]


async def _researcher(db: Any, lead: Agent) -> Agent:
    """The research specialist if there is one (has web_search), else the lead itself."""
    agents = (await db.execute(select(Agent).where(Agent.status == AgentStatus.active).order_by(Agent.id))).scalars().all()
    for a in agents:
        if not a.is_chief and "web_search" in (a.tools or []) and "research" in f"{a.name} {a.title}".lower():
            return a
    return next((a for a in agents if not a.is_chief and "web_search" in (a.tools or [])), lead)


async def start(*, lead_agent_id: int, question: str, conversation_id: int | None, angles: list[str] | None = None) -> ResearchJob:
    async with sessionmaker()() as db:
        lead = await db.get(Agent, lead_agent_id)
        assert lead is not None
        researcher = await _researcher(db, lead)
        job = ResearchJob(question=question.strip(), status="planning", lead_agent_id=lead.id, researcher_agent_id=researcher.id,
                          conversation_id=conversation_id, angles=[{"angle": a, "status": "waiting", "findings": ""} for a in (angles or [])][:MAX_ANGLES])  # fmt: skip
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job


async def _save(job_id: int, **fields: Any) -> None:
    async with sessionmaker()() as db:
        job = await db.get(ResearchJob, job_id)
        if job is not None:
            for k, v in fields.items():
                setattr(job, k, v)
            await db.commit()
    await events.publish({"type": "research_progress", "job_id": job_id, "status": fields.get("status")})


async def run(job_id: int) -> None:
    """Run a research job; any unexpected error ends it as failed (never stuck in 'researching')."""
    try:
        await _run(job_id)
    except Exception:  # noqa: BLE001
        log.exception("research job %s crashed", job_id)
        await _save(job_id, status="failed", error="Research stopped because of an internal error. Try again.", finished_at=utcnow())


async def _run(job_id: int) -> None:
    """The whole pipeline (spawned in the background)."""
    from app.runtime.agent_loop import run_loop
    from app.runtime.context import build_system
    from app.services import memory, skills
    from app.services.board import post_to_board
    from app.services.quality import _read_only_tools
    from app.tools.base import ToolContext, granted

    s = get_settings()
    async with sessionmaker()() as db:
        job = await db.get(ResearchJob, job_id)
        if job is None:
            return
        lead = await db.get(Agent, job.lead_agent_id) if job.lead_agent_id else None
        researcher = await db.get(Agent, job.researcher_agent_id) if job.researcher_agent_id else lead
        if lead is None or researcher is None:
            return
        from app.db import tenancy

        company = await tenancy.current_row(db)
        system = build_system(researcher, company, [
            "You are one of several researchers working in parallel on different angles of the same question. Cover ONLY "
            "your angle, thoroughly, with sources: put the URL next to every fact. Use only what you found or know for "
            "sure; say when something is unclear. Finish with a short list of key facts.",
            await skills.context_for(db, researcher), await memory.context_for(researcher.id)])  # fmt: skip
        tools = _read_only_tools(granted(researcher), researcher.model)
        question, angles = job.question, [a["angle"] for a in job.angles or []]
        lead_id, lead_model, researcher_id, researcher_model, conversation_id = lead.id, lead.model, researcher.id, researcher.model, job.conversation_id
    try:
        if not angles:
            text, _ = await gateway.complete(model=s.model_worker, system=PLAN_SYSTEM, prompt=question, max_tokens=400, effort="low",
                                             meta=CallMeta(agent_id=lead_id, purpose="research_plan"))  # fmt: skip
            angles = _angles_from(text, question)
        state = [{"angle": a, "status": "researching", "findings": ""} for a in angles]
        await _save(job_id, angles=state, status="researching")
        save_lock = asyncio.Lock()  # researchers finish concurrently: snapshot + write together, or a stale snapshot can win

        async def one(i: int, angle: str) -> None:
            ctx = ToolContext(agent_id=researcher_id)
            result = await run_loop(ctx, model=researcher_model, system=system, tools=tools, purpose="research",
                                    messages=[{"role": "user", "content": f"Question: {question}\n\nYour angle: {angle}"}])  # fmt: skip
            async with save_lock:
                state[i] = {"angle": angle, "status": "error" if result.error and not result.text else "done",
                            "findings": result.text or f"(no findings: {result.error})"}  # fmt: skip
                await _save(job_id, angles=[dict(a) for a in state])

        await asyncio.gather(*(one(i, a) for i, a in enumerate(angles)))
        findings = "\n\n".join(f"## Angle {i}: {a['angle']}\n{a['findings']}" for i, a in enumerate(state, 1))
        await _save(job_id, status="comparing")
        comparison, _ = await gateway.complete(model=s.model_worker, system=COMPARE_SYSTEM, prompt=f"Question: {question}\n\n{findings}",
                                               max_tokens=2000, effort="medium", meta=CallMeta(agent_id=lead_id, purpose="research_compare"))  # fmt: skip
        await _save(job_id, comparison=comparison, status="writing")
        report, _ = await gateway.complete(
            model=lead_model, max_tokens=6000, effort="medium", meta=CallMeta(agent_id=lead_id, purpose="research_report"),
            system="You write a clear, well-structured research report for a small automation agency's founder. Use headings, "
                   "bullets and tables. Every fact keeps its source as a markdown link. End with 'Recommendations' and 'Open questions'.",
            prompt=f"Question: {question}\n\nComparison of findings:\n{comparison}\n\nAll findings:\n{findings}",
        )  # fmt: skip
    except LLMError as exc:
        await _save(job_id, status="failed", error=str(exc), finished_at=utcnow())
        return
    async with sessionmaker()() as db:
        job = await db.get(ResearchJob, job_id)
        lead = await db.get(Agent, lead_id)
        title = f"Research: {question[:120]}"
        d = Deliverable(title=title, kind=DeliverableKind.markdown, content=report, agent_id=lead_id)
        db.add(d)
        await db.flush()
        job.report, job.deliverable_id, job.status, job.finished_at = report, d.id, "done", utcnow()
        if lead is not None:
            await post_to_board(db, lead, report, conversation_id=conversation_id,
                                cards=[{"kind": "research", "job_id": job_id, "title": title},
                                       {"kind": "deliverable", "deliverable_id": d.id, "title": title}])  # fmt: skip
        await db.commit()
    await events.publish({"type": "research_progress", "job_id": job_id, "status": "done"})


def job_out(job: ResearchJob) -> dict[str, Any]:
    return {"id": job.id, "question": job.question, "status": job.status, "conversation_id": job.conversation_id,
            "angles": [{"angle": a.get("angle"), "status": a.get("status"), "findings": (a.get("findings") or "")[:800]} for a in job.angles or []],
            "comparison": job.comparison[:3000], "deliverable_id": job.deliverable_id, "error": job.error,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None}  # fmt: skip
