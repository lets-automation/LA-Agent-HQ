"""Org tools: hire_agent (needs Board approval), pause_agent, update_agent_instructions."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, InboxKind
from app.runtime.queue import commit_and_wake
from app.services import revisions
from app.services.agents import AgentRuleError, AgentSpec, notify
from app.services.hiring import propose
from app.tools.base import Tool, ToolContext, ToolError, register


async def _agent_by_name(db: object, name: str) -> Agent | None:
    q = select(Agent).where(func.lower(Agent.name) == name.strip().lower(), Agent.status != AgentStatus.terminated)
    return (await db.execute(q)).scalars().first()  # type: ignore[attr-defined]


class HireInput(BaseModel):
    name: str = Field(description="Short role-based name, e.g. 'Competitor Watcher'")
    title: str = Field(description="Job title")
    role_description: str = Field(description="One or two sentences: what this agent is for")
    system_prompt: str = Field(description="Specific, testable instructions: role, inputs, outputs, quality bar, when to escalate")
    model: str = Field(default="worker", description="chief (hardest reasoning), worker (most work) or cheap (simple, high-volume)")
    tools: list[str] = Field(description="Tool names the agent may use, e.g. web_search, web_fetch, knowledge_search, task_update, task_comment, task_list, save_deliverable, memory_read, memory_write")
    heartbeat_cron: str | None = Field(default=None, description="When it wakes to check its inbox (5-field cron, IST), or null for on-demand only")
    monthly_budget_usd: float = Field(default=10.0, description="Monthly AI spend cap in USD")
    manager: str | None = Field(default=None, description="Name of the agent it reports to (default: you)")
    reason: str = Field(description="Why the company needs this hire (the skill gap)")


async def _hire(ctx: ToolContext, args: HireInput) -> str:
    async with sessionmaker()() as db:
        manager = await _agent_by_name(db, args.manager) if args.manager else await db.get(Agent, ctx.agent_id)
        if manager is None:
            raise ToolError(f"No agent called {args.manager!r}.")
        spec = AgentSpec(
            name=args.name, title=args.title, role_description=args.role_description, system_prompt=args.system_prompt,
            model=args.model, tools=args.tools, heartbeat_cron=args.heartbeat_cron,
            monthly_budget_usd=args.monthly_budget_usd, manager_id=manager.id,
        )  # fmt: skip
        try:
            hire = await propose(db, spec, args.reason, proposed_by_agent_id=ctx.agent_id, conversation_id=ctx.conversation_id)
        except AgentRuleError as exc:
            raise ToolError(f"Hire not submitted: {exc}") from exc
        await commit_and_wake(db)
        status, hire_id = hire.status.value, hire.id
    await ctx.card({"kind": "hire", "hire_id": hire_id, "title": f"Hire proposal: {args.name}"})
    if status == "approved":
        return f"Hire #{hire_id} auto-approved: {args.name} has joined and reports to {manager.name}."
    return (
        f"Hire request #{hire_id} for {args.name} submitted. It waits for the Board's approval in Approvals "
        "(and as a card in this chat). Tell the Board briefly why you proposed it."
    )


class PauseInput(BaseModel):
    agent: str = Field(description="Agent name")
    paused: bool = Field(default=True, description="true = pause, false = resume")
    reason: str = Field(description="Why (shown in the agent's inbox and the activity log)")


async def _pause(ctx: ToolContext, args: PauseInput) -> str:
    async with sessionmaker()() as db:
        agent = await _agent_by_name(db, args.agent)
        if agent is None:
            raise ToolError(f"No agent called {args.agent!r}.")
        if agent.is_chief:
            raise ToolError("Only the Board can pause the Chief.")
        agent.status = AgentStatus.paused if args.paused else AgentStatus.active
        await notify(db, agent.id, InboxKind.message, f"You were {'paused' if args.paused else 'resumed'} by your manager: {args.reason}")
        await commit_and_wake(db)
    return f"{agent.name} is now {agent.status.value}."


class InstructionsInput(BaseModel):
    agent: str = Field(description="Agent name")
    system_prompt: str = Field(min_length=20, description="The complete new instructions (replaces the old ones)")
    reason: str = Field(description="What changed and why")


async def _instructions(ctx: ToolContext, args: InstructionsInput) -> str:
    async with sessionmaker()() as db:
        agent = await _agent_by_name(db, args.agent)
        if agent is None:
            raise ToolError(f"No agent called {args.agent!r}.")
        if agent.id == ctx.agent_id or agent.is_chief:
            raise ToolError("Only the Board can change the Chief's instructions.")
        before = revisions.snapshot(agent)
        agent.system_prompt = args.system_prompt.strip()
        await revisions.record(db, agent, before, changed_by=f"agent:{ctx.agent_id}", reason=args.reason[:2000])
        await notify(db, agent.id, InboxKind.message, f"Your instructions were updated: {args.reason}")
        await commit_and_wake(db)
    return f"Updated {agent.name}'s instructions."


register(Tool(
    name="hire_agent",
    description=(
        "Propose hiring a new specialist agent for a real, recurring skill gap. Creates a hire request that the Board "
        "must approve (shown as a card in chat and in Approvals). Write the system_prompt as specific, testable "
        "instructions: role, inputs, outputs, quality bar, when to escalate."
    ),
    input_model=HireInput, side_effect="write", handler=_hire,
    status=lambda a: f"Proposed hiring {a.name}",
))  # fmt: skip
register(Tool(
    name="pause_agent",
    description="Pause (or resume) an agent you manage. Paused agents do no work and make no AI calls.",
    input_model=PauseInput, side_effect="write", handler=_pause,
    status=lambda a: f"{'Paused' if a.paused else 'Resumed'} {a.agent}",
))  # fmt: skip
register(Tool(
    name="update_agent_instructions",
    description="Replace an agent's instructions (system prompt) when its output keeps missing the quality bar.",
    input_model=InstructionsInput, side_effect="write", handler=_instructions,
    status=lambda a: f"Updated {a.agent}'s instructions",
))  # fmt: skip


class TeamInput(BaseModel):
    include_paused: bool = Field(default=True, description="Also list paused agents")


async def _team(ctx: ToolContext, args: TeamInput) -> str:
    from app.models import Task, TaskStatus

    async with sessionmaker()() as db:
        agents = list((await db.execute(select(Agent).where(Agent.status != AgentStatus.terminated).order_by(Agent.id))).scalars())
        counts: dict[tuple[int | None, str], int] = {
            (aid, st.value if hasattr(st, "value") else str(st)): n
            for aid, st, n in (await db.execute(select(Task.assignee_agent_id, Task.status, func.count())
                                                .group_by(Task.assignee_agent_id, Task.status))).all()
        }  # fmt: skip
    names = {a.id: a.name for a in agents}
    lines = []
    for a in agents:
        if a.status == AgentStatus.paused and not args.include_paused:
            continue
        open_n = sum(counts.get((a.id, s.value), 0) for s in (TaskStatus.todo, TaskStatus.in_progress, TaskStatus.review, TaskStatus.blocked))
        done_n = counts.get((a.id, TaskStatus.done.value), 0)
        duties = ", ".join(d.get("name", "duty") for d in a.duties or []) or "none"
        lines.append(
            f"## {a.name}{' (you)' if a.id == ctx.agent_id else ''}\n"
            f"- Title: {a.title or '-'} · status: {a.status.value} · reports to: {names.get(a.manager_id, 'the Board')}\n"
            f"- Role: {' '.join((a.role_description or '').split())[:400] or '-'}\n"
            f"- Tools: {', '.join(sorted(a.tools)) or 'none'}\n"
            f"- Heartbeat: {a.heartbeat_cron or 'on demand'} · duties: {duties}\n"
            f"- Tasks: {open_n} open, {done_n} done · last run: {a.last_run_at.isoformat() if a.last_run_at else 'never'}"
        )
    return "\n\n".join(lines) or "No agents."


register(Tool(
    name="team_list",
    description="List the company's agents: role, manager, status, tools, schedule and task load. Use it before "
                "delegating or proposing a hire.",
    input_model=TeamInput, side_effect="read", handler=_team, status=lambda a: "Checked the team",
))  # fmt: skip
