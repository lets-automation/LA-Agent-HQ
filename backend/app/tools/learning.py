"""Learning tools (Group C): `skill_propose` (an agent turns a method that worked into a reusable skill; the Board
approves) and `history_search` (recall earlier chats, tasks and deliverables)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.db.session import sessionmaker
from app.models import Agent, Conversation, Deliverable, Message, Skill, Task
from app.runtime.queue import commit_and_wake
from app.services import revisions
from app.services import skills as skills_svc
from app.tools.base import Tool, ToolContext, ToolError, register

# --- skill_propose --------------------------------------------------------------------------------------------------


class SkillProposeInput(BaseModel):
    name: str = Field(min_length=3, max_length=80, description="Short name of the method, e.g. 'Jeweller follow-up in Gujarati'")
    description: str = Field(default="", max_length=300, description="When to use it")
    instructions: str = Field(min_length=40, max_length=8000, description="Step-by-step how-to another agent can follow (inputs, steps, output format, quality bar)")
    reason: str = Field(max_length=1000, description="What task taught you this and why it's worth keeping")
    attach_to_me: bool = Field(default=True, description="Also give the skill to you once approved")


async def _propose_check(_ctx: ToolContext, args: SkillProposeInput) -> None:
    async with sessionmaker()() as db:
        if (await db.execute(select(Skill.id).where(Skill.name == " ".join(args.name.split())))).first():
            raise ToolError(f"A skill called {args.name!r} already exists. Pick another name or ask the Board to update it.")


async def _propose(ctx: ToolContext, args: SkillProposeInput) -> str:
    """Runs only after the Board approves (external tool → Approvals)."""
    async with sessionmaker()() as db:
        try:
            skill = await skills_svc.create(db, name=args.name, description=args.description, instructions=args.instructions,
                                            test_inputs=[], by=f"agent:{ctx.agent_id}")  # fmt: skip
        except skills_svc.SkillError as exc:
            raise ToolError(str(exc)) from exc
        note = f"Skill {skill.name!r} created."
        agent = await db.get(Agent, ctx.agent_id)
        if args.attach_to_me and agent is not None:
            before = revisions.snapshot(agent)
            agent.skills = sorted({*(int(i) for i in agent.skills or [] if str(i).isdigit()), skill.id})
            await revisions.record(db, agent, before, changed_by=f"agent:{agent.id}", reason=f"Learned skill {skill.name}")
            note += f" {agent.name} has it now."
        await commit_and_wake(db)
    return note


register(Tool(
    name="skill_propose",
    description=(
        "Propose a reusable skill after you solved something non-obvious (a method, format or checklist that will help "
        "again). The Board approves it; then it's saved to the Skills library (and given to you)."
    ),
    input_model=SkillProposeInput, side_effect="external", handler=_propose, pre_check=_propose_check,
    status=lambda a: f"Proposed skill: {a.name}",
    preview=lambda a: f"New skill proposed: {a.name}\nWhy: {a.reason}\n\n{a.instructions}",
))  # fmt: skip


# --- history_search -------------------------------------------------------------------------------------------------

SNIPPET = 220


class HistoryInput(BaseModel):
    query: str = Field(min_length=2, max_length=300, description="Words to look for (names, topics, clients)")
    scope: Literal["all", "chats", "tasks", "deliverables"] = "all"
    limit: int = Field(default=8, ge=1, le=20)


def _snippet(text: str, words: list[str]) -> str:
    low = text.lower()
    pos = min((low.find(w) for w in words if w in low), default=0)
    start = max(0, pos - SNIPPET // 3)
    piece = " ".join(text[start : start + SNIPPET].split())
    return ("…" if start else "") + piece + ("…" if start + SNIPPET < len(text) else "")


def _score(text: str, words: list[str]) -> int:
    low = text.lower()
    return sum(low.count(w) for w in words) + (3 if all(w in low for w in words) else 0)


async def _history(ctx: ToolContext, args: HistoryInput) -> str:
    words = [w for w in re.findall(r"[\wऀ-૿]{3,}", args.query.lower())][:8]
    if not words:
        raise ToolError("Give at least one word of 3+ letters to search for.")
    hits: list[tuple[int, str]] = []
    async with sessionmaker()() as db:
        # Chats are private per person: only the chats of the person this agent is talking to right now
        # (none in background runs, where no one is asking).
        if args.scope in ("all", "chats") and ctx.user_id is not None:
            rows = (await db.execute(select(Message, Conversation.title).join(Conversation, Conversation.id == Message.conversation_id)
                                     .where(Conversation.agent_id == ctx.agent_id, Conversation.user_id == ctx.user_id,
                                            or_(*[func.lower(Message.content).contains(w) for w in words]))
                                     .order_by(Message.id.desc()).limit(200))).all()  # fmt: skip
            for m, title in rows:
                who = "Board" if m.role == "user" else "you"
                hits.append((_score(m.content, words), f"[chat \"{title}\" · {m.created_at:%d %b %Y} · {who}] {_snippet(m.content, words)}"))
        if args.scope in ("all", "tasks"):
            names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
            cols = (Task.title, Task.description, Task.result_summary)
            rows = (await db.execute(select(Task).where(or_(*[func.lower(c).contains(w) for c in cols for w in words]))
                                     .order_by(Task.id.desc()).limit(200))).scalars()  # fmt: skip
            for t in rows:
                body = f"{t.title}\n{t.description}\n{t.result_summary}"
                hits.append((_score(body, words) + 1, f"[task #{t.id} \"{t.title}\" · {t.status.value} · {names.get(t.assignee_agent_id or 0, 'unassigned')} · "
                                                     f"{t.created_at:%d %b %Y}] {_snippet(t.result_summary or t.description or t.title, words)}"))  # fmt: skip
        if args.scope in ("all", "deliverables"):
            rows = (await db.execute(select(Deliverable).where(or_(*[func.lower(c).contains(w) for c in (Deliverable.title, Deliverable.content) for w in words]))
                                     .order_by(Deliverable.id.desc()).limit(100))).scalars()  # fmt: skip
            for d in rows:
                hits.append((_score(f"{d.title}\n{d.content}", words) + 1, f"[deliverable #{d.id} \"{d.title}\" · {d.created_at:%d %b %Y}] {_snippet(d.content, words)}"))
    if not hits:
        return f"Nothing found for: {' '.join(words)}."
    hits.sort(key=lambda h: -h[0])
    return "\n".join(h[1] for h in hits[: args.limit])


register(Tool(
    name="history_search",
    description="Search earlier work: your past chats, the company's tasks (with results) and deliverables. Use it before redoing something or to recall what a client said.",
    input_model=HistoryInput, side_effect="read", handler=_history, status=lambda a: f"Searched history: {a.query}",
))  # fmt: skip
