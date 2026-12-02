"""Memory notes: what agents see in their context, and the automatic 'lessons learned' after a finished task."""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.config import get_settings
from app.db.session import sessionmaker
from app.llm import gateway
from app.llm.gateway import CallMeta, LLMError
from app.models import Agent, Memory, MemoryScope, Task, TaskComment

log = logging.getLogger(__name__)

COMPANY_CHARS = 4000
AGENT_CHARS = 2500


def _render(notes: list[Memory], limit: int) -> str:
    out, used = [], 0
    for n in notes:
        line = f"- {n.key}: {n.content.strip()}"
        if used + len(line) > limit:
            break
        out.append(line)
        used += len(line)
    return "\n".join(out)


async def context_for(agent_id: int) -> str:
    """Company memory + the agent's own notes (newest first, size-capped) for the system prompt."""
    async with sessionmaker()() as db:
        company = (await db.execute(select(Memory).where(Memory.scope == MemoryScope.company).order_by(Memory.updated_at.desc()))).scalars().all()
        mine = (await db.execute(select(Memory).where(Memory.scope == MemoryScope.agent, Memory.agent_id == agent_id)
                                 .order_by(Memory.updated_at.desc()).limit(50))).scalars().all()  # fmt: skip
    parts = []
    if company:
        parts.append("Company memory (facts and preferences from the Board — follow them):\n" + _render(list(company), COMPANY_CHARS))
    if mine:
        parts.append("Your own notes and lessons from past work:\n" + _render(list(mine), AGENT_CHARS))
    return "\n\n".join(parts)


LESSON_SYSTEM = (
    "You extract reusable lessons from finished work for an AI agent's memory. Reply with 1-3 short bullet points "
    "(max 25 words each) the agent should remember next time: what worked, what the reviewer wanted, pitfalls. "
    "No restating the task. If there is nothing reusable, reply exactly NONE."
)


async def record_lesson(task_id: int) -> Memory | None:
    """After a task is done: a short 'lessons learned' note in the assignee's memory (once per task)."""
    async with sessionmaker()() as db:
        task = await db.get(Task, task_id)
        if task is None or task.assignee_agent_id is None:
            return None
        if (await db.execute(select(Memory.id).where(Memory.task_id == task_id, Memory.source == "lesson"))).first():
            return None
        agent = await db.get(Agent, task.assignee_agent_id)
        comments = (await db.execute(select(TaskComment).where(TaskComment.task_id == task_id).order_by(TaskComment.id))).scalars().all()
        title, agent_id = task.title, task.assignee_agent_id
        prompt = (
            f"Agent: {agent.name if agent else 'agent'}\nTask: {task.title}\nDescription: {task.description[:1500]}\n"
            f"Result: {task.result_summary[:2000]}\nDiscussion:\n" + "\n".join(f"- {c.body[:400]}" for c in comments[-10:])
        )
    try:
        text_, _ = await gateway.complete(model=get_settings().model_cheap, system=LESSON_SYSTEM, prompt=prompt,
                                          meta=CallMeta(agent_id=agent_id, task_id=task_id, purpose="lesson"), max_tokens=400)  # fmt: skip
    except LLMError as exc:
        log.info("no lesson for task %s: %s", task_id, exc)
        return None
    if not text_ or text_.strip().upper().startswith("NONE"):
        return None
    async with sessionmaker()() as db:
        note = Memory(scope=MemoryScope.agent, agent_id=agent_id, key=f"Lesson: {title[:150]}", content=text_.strip()[:1500],
                      source="lesson", task_id=task_id)  # fmt: skip
        db.add(note)
        await db.commit()
        return note


SKILL_SUGGEST_MIN_STEPS = 6  # a task that took this many tool steps (or review rounds) may hold a reusable method
SKILL_SYSTEM = (
    "You decide whether a finished task taught an AI agent a reusable method worth saving as a skill (a procedure, "
    "format or checklist that will clearly help on similar future tasks). Most tasks don't. Reply with JSON only: "
    '{"propose": false} or {"propose": true, "name": "<3-6 words>", "description": "<when to use it>", '
    '"instructions": "<numbered steps another agent can follow, with output format and quality bar>", "reason": "<one line>"}.'
)


async def after_task_done(task_id: int) -> None:
    """Lesson note, then (hard tasks only) a skill proposal for the Board."""
    await record_lesson(task_id)
    await suggest_skill(task_id)


async def suggest_skill(task_id: int) -> bool:
    """If the task was hard, ask MODEL_CHEAP whether its method is reusable; if so, file `skill_propose` for approval."""
    import json
    import re

    from app.db import tenancy
    from app.models import Approval, Mission, Run
    from app.services import approvals
    from app.tools.base import REGISTRY, ToolContext

    async with sessionmaker()() as db:
        task = await db.get(Task, task_id)
        if task is None or task.assignee_agent_id is None:
            return False
        company = await tenancy.current_row(db)
        if company is not None and (company.settings_json or {}).get("skill_suggestions") is False:
            return False
        if (await db.execute(select(Approval.id).where(Approval.task_id == task_id, Approval.action_type == "skill_propose"))).first():
            return False
        runs = (await db.execute(select(Run).where(Run.task_id == task_id))).scalars().all()
        steps = sum(len(r.steps_json or []) for r in runs)
        rounds = 0
        if task.mission_id:
            mission = await db.get(Mission, task.mission_id)
            rounds = int(((mission.reviews or {}).get(str(task.id)) or {}).get("attempts", 0)) if mission else 0
        if steps < SKILL_SUGGEST_MIN_STEPS and rounds == 0:
            return False
        agent_id = task.assignee_agent_id
        tools_used = sorted({s.get("tool", "") for r in runs for s in (r.steps_json or []) if s.get("tool")})
        prompt = (f"Task: {task.title}\nDescription: {task.description[:1500]}\nResult: {task.result_summary[:2500]}\n"
                  f"Tool steps: {steps} ({', '.join(tools_used)}); review rounds: {rounds}")  # fmt: skip
    try:
        text_, _ = await gateway.complete(model=get_settings().model_cheap, system=SKILL_SYSTEM, prompt=prompt, max_tokens=1200,
                                          meta=CallMeta(agent_id=agent_id, task_id=task_id, purpose="skill_suggest"))  # fmt: skip
    except LLMError as exc:
        log.info("no skill suggestion for task %s: %s", task_id, exc)
        return False
    m = re.search(r"\{.*\}", text_ or "", re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        return False
    if not data.get("propose"):
        return False
    tool = REGISTRY["skill_propose"]
    try:
        args = tool.input_model.model_validate({**data, "reason": str(data.get("reason") or f"Learned from task #{task_id}")[:1000]})
        ctx = ToolContext(agent_id=agent_id, task_id=task_id)
        if tool.pre_check is not None:
            await tool.pre_check(ctx, args)
        await approvals.submit(ctx, tool, args)
    except Exception as exc:  # noqa: BLE001 — a weak suggestion must never break anything
        log.info("skill suggestion for task %s dropped: %s", task_id, exc)
        return False
    return True
