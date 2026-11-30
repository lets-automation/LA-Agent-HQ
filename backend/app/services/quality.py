"""Feedback (👍/👎 → lessons in the agent's memory) and quality checks (saved test tasks, judged and scored).

Quality checks run the agent for real (same system context, skills, memory) but with **read-only tools only**, so
a check can never change data or contact anyone. A judge model then scores the answer 0-10 against the check's
criteria. Each run records the agent's config version, so the score history shows whether an instruction change
made things better or worse.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import func, select

from app.config import get_settings
from app.db import tenancy
from app.db.session import sessionmaker
from app.llm import gateway
from app.llm.gateway import CallMeta, LLMError
from app.models import Agent, AgentRevision, Conversation, EvalCase, EvalRun, Feedback, Memory, MemoryScope, Message
from app.runtime.events import publish

log = logging.getLogger(__name__)

FEEDBACK_SYSTEM = (
    "You turn feedback from the company's founder about an AI agent's answer into 1-2 short, concrete lessons the "
    "agent should follow next time (imperative bullets, max 40 words each, no names of private people). If the "
    "feedback gives nothing to learn, answer exactly NONE."
)
JUDGE_SYSTEM = (
    "You grade an AI agent's answer for a small automation agency. Compare the ANSWER with the CRITERIA only. Reply "
    'with JSON only: {"score": <0-10 integer>, "passed": <true if score >= 7>, "notes": "<max 3 short sentences: '
    'what was good, what was missing>"}.'
)


# --------------------------------------------------------------------------------------------- feedback


async def _context(db: Any, message: Message) -> tuple[str, str]:
    """(the question it answered, the answer)."""
    question = (await db.execute(select(Message).where(Message.conversation_id == message.conversation_id, Message.role == "user",
                                                       Message.id < message.id).order_by(Message.id.desc()))).scalars().first()  # fmt: skip
    return (question.content if question else ""), message.content


async def record_feedback_lesson(feedback_id: int) -> str | None:
    """A 👎 (or a 👍 with a comment) becomes a lesson note in the agent's memory."""
    async with sessionmaker()() as db:
        fb = await db.get(Feedback, feedback_id)
        if fb is None or fb.agent_id is None or fb.message_id is None:
            return None
        message = await db.get(Message, fb.message_id)
        if message is None:
            return None
        question, answer = await _context(db, message)
        agent = await db.get(Agent, fb.agent_id)
        prompt = (f"Agent: {agent.name if agent else 'agent'}\nQuestion: {question[:1500]}\nAgent's answer: {answer[:3000]}\n"
                  f"Founder's rating: {'👍 good' if fb.rating > 0 else '👎 bad'}\nFounder's comment: {fb.comment or '(none)'}")  # fmt: skip
        agent_id = fb.agent_id
    try:
        text, _ = await gateway.complete(model=get_settings().model_cheap, system=FEEDBACK_SYSTEM, prompt=prompt, max_tokens=300,
                                         meta=CallMeta(agent_id=agent_id, purpose="feedback"))  # fmt: skip
    except LLMError as exc:
        log.info("no lesson from feedback %s: %s", feedback_id, exc)
        return None
    if not text or text.strip().upper().startswith("NONE"):
        return None
    async with sessionmaker()() as db:
        fb = await db.get(Feedback, feedback_id)
        db.add(Memory(scope=MemoryScope.agent, agent_id=agent_id, key=f"Feedback: {(question or 'an answer')[:120]}",
                      content=text.strip()[:1500], source="feedback"))  # fmt: skip
        if fb is not None:
            fb.lesson = text.strip()[:1500]
        await db.commit()
    return text.strip()


async def save_as_check(message: Message, *, created_by: str) -> EvalCase:
    """Turn a good answer into a quality check: the same question, judged against what made this answer good."""
    async with sessionmaker()() as db:
        msg = await db.get(Message, message.id)
        assert msg is not None
        conv = await db.get(Conversation, msg.conversation_id)
        question, answer = await _context(db, msg)
        if not question.strip() or conv is None:
            raise ValueError("There's no question before this answer to test with.")
        case = EvalCase(agent_id=conv.agent_id, name=(question.strip().splitlines()[0][:100] or "Saved answer"), prompt=question.strip()[:8000],
                        criteria=("Covers the same essentials as this answer the founder approved (wording may differ):\n\n" + answer.strip()[:3000]),
                        created_by=created_by)  # fmt: skip
        db.add(case)
        await db.commit()
        await db.refresh(case)
        return case


# --------------------------------------------------------------------------------------------- quality checks


def _read_only_tools(allowed: list[str], model: str) -> list[dict[str, Any]]:
    from app.tools.base import ALWAYS_ALLOWED, REGISTRY, SERVER_TOOL_NAMES, tools_for

    safe = [n for n in set(allowed) | set(ALWAYS_ALLOWED) if n in SERVER_TOOL_NAMES or (n in REGISTRY and REGISTRY[n].side_effect == "read")]
    return tools_for(safe, model)


def _parse_judgement(text: str) -> tuple[int | None, bool | None, str]:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    score = data.get("score")
    try:
        score = max(0, min(10, int(score))) if score is not None else None
    except (TypeError, ValueError):
        score = None
    passed = data.get("passed")
    passed = bool(passed) if passed is not None else (score >= 7 if score is not None else None)
    return score, passed, str(data.get("notes") or text.strip())[:1000]


async def start_run(case_id: int) -> int:
    """Create the run row (status running) and return its id. Call `execute_run` (usually in the background)."""
    async with sessionmaker()() as db:
        case = await db.get(EvalCase, case_id)
        if case is None:
            raise ValueError("Check not found.")
        version = (await db.execute(select(func.max(AgentRevision.version)).where(AgentRevision.agent_id == case.agent_id))).scalar()
        run = EvalRun(case_id=case.id, agent_id=case.agent_id, agent_version=version, status="running")
        db.add(run)
        await db.commit()
        return run.id


async def execute_run(run_id: int) -> None:
    from app.db import tenancy as _t
    from app.runtime.agent_loop import run_loop
    from app.runtime.context import build_system
    from app.services import memory, skills
    from app.services.agents import roster_text
    from app.tools.base import ToolContext

    async with sessionmaker()() as db:
        run = await db.get(EvalRun, run_id)
        owner = await db.get(Agent, run.agent_id, execution_options={"all_companies": True}) if run else None
        if owner is not None:
            _t.set_company(owner.company_id)
        case = await db.get(EvalCase, run.case_id) if run else None
        agent = await db.get(Agent, run.agent_id) if run else None
        if run is None or case is None or agent is None:
            return
        company = await tenancy.current_row(db)
        system = build_system(agent, company, [
            "This is a quality check: answer as you normally would. Only read-only tools are available, and nothing you "
            "do here is sent or saved.",
            await roster_text(db, agent.id), await skills.context_for(db, agent), await memory.context_for(agent.id)])  # fmt: skip
        tools = _read_only_tools(list(agent.tools or []), agent.model)
        model, agent_id, prompt, criteria, name = agent.model, agent.id, case.prompt, case.criteria, case.name

    ctx = ToolContext(agent_id=agent_id)  # no run/task/chat: nothing is reported anywhere
    result = await run_loop(ctx, model=model, system=system, messages=[{"role": "user", "content": prompt}], tools=tools, purpose="eval")
    score, passed, notes, cost = None, None, "", result.cost_usd
    error = result.error if result.stop in ("error", "timeout") else None
    if not error:
        try:
            verdict, usage = await gateway.complete(
                model=get_settings().model_worker, system=JUDGE_SYSTEM, max_tokens=500, effort="low",
                prompt=f"CRITERIA:\n{criteria}\n\nTASK GIVEN TO THE AGENT:\n{prompt[:4000]}\n\nANSWER:\n{result.text[:8000] or '(empty)'}",
                meta=CallMeta(agent_id=agent_id, purpose="eval_judge"),
            )  # fmt: skip
            score, passed, notes = _parse_judgement(verdict)
            cost += usage.cost_usd
        except LLMError as exc:
            error = f"The judge couldn't score it: {exc}"
    async with sessionmaker()() as db:
        run = await db.get(EvalRun, run_id)
        if run is None:
            return
        run.output, run.score, run.passed, run.notes, run.error = result.text[:20_000], score, passed, notes, error
        run.cost_usd, run.status = round(cost, 6), "error" if error else "done"
        await db.commit()
    await publish({"type": "eval_finished", "run_id": run_id, "agent_id": agent_id, "case": name, "score": score, "passed": passed})


def run_out(r: EvalRun) -> dict[str, Any]:
    return {"id": r.id, "case_id": r.case_id, "agent_version": r.agent_version, "status": r.status, "output": r.output,
            "score": r.score, "passed": r.passed, "notes": r.notes, "error": r.error, "cost_usd": r.cost_usd,
            "created_at": r.created_at.isoformat() if r.created_at else None}  # fmt: skip


async def cases_out(agent_id: int) -> list[dict[str, Any]]:
    async with sessionmaker()() as db:
        cases = list((await db.execute(select(EvalCase).where(EvalCase.agent_id == agent_id).order_by(EvalCase.id))).scalars())
        out = []
        for c in cases:
            runs = (await db.execute(select(EvalRun).where(EvalRun.case_id == c.id).order_by(EvalRun.id.desc()).limit(10))).scalars()
            out.append({"id": c.id, "name": c.name, "prompt": c.prompt, "criteria": c.criteria, "created_by": c.created_by,
                        "created_at": c.created_at.isoformat() if c.created_at else None, "runs": [run_out(r) for r in runs]})  # fmt: skip
        return out

