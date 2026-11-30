"""Mission tools: `mission_start` (the Chief turns one request into a team plan) and `team_message` (any agent can
message a teammate)."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, InboxKind
from app.runtime.queue import commit_and_wake
from app.services import missions
from app.services.agents import notify
from app.tools.base import Tool, ToolContext, ToolError, register


class Step(BaseModel):
    title: str = Field(max_length=200, description="Short imperative title of this step")
    description: str = Field(description="Exactly what this specialist must deliver, with the quality bar and format")
    agent: str | None = Field(default=None, description="Name of the agent who does it (from your team)")
    hire_request_id: int | None = Field(default=None, description="If nobody fits: the id from hire_agent; the step waits for the hire")
    depends_on: list[int] = Field(default_factory=list, description="Numbers (1-based) of earlier steps whose results this step needs")


class MissionInput(BaseModel):
    title: str = Field(max_length=200, description="Short name of the whole job")
    brief: str = Field(description="What the Board asked for, in full, including any details they gave")
    steps: list[Step] = Field(min_length=1, max_length=missions.MAX_STEPS)


async def _mission(ctx: ToolContext, args: MissionInput) -> str:
    async with sessionmaker()() as db:
        lead = await db.get(Agent, ctx.agent_id)
        if lead is None:
            raise ToolError("Unknown agent.")
        try:
            mission, steps = await missions.start(db, lead=lead, title=args.title, brief=args.brief, steps=[s.model_dump() for s in args.steps],
                                                  conversation_id=ctx.conversation_id, created_by=f"agent:{lead.id}")  # fmt: skip
        except missions.MissionError as exc:
            raise ToolError(str(exc)) from exc
        started = [n for n, t in enumerate(steps, 1) if t.status.value == "todo"]
        waiting_hire = [n for n, t in enumerate(steps, 1) if t.waiting_hire_id]
        mission_id, title = mission.id, mission.title
        await commit_and_wake(db)
    await ctx.card({"kind": "mission", "mission_id": mission_id, "title": title})
    parts = [f"Mission #{mission_id} started with {len(steps)} step(s)."]
    if started:
        parts.append(f"Working now (in parallel): step {', '.join(map(str, started))}.")
    if len(started) + len(waiting_hire) < len(steps):
        parts.append("The other steps start automatically when the steps they depend on are finished.")
    if waiting_hire:
        parts.append(f"Step {', '.join(map(str, waiting_hire))} wait(s) for the Board to approve the hire.")
    parts.append("When everything is finished you'll combine the results; the final answer is posted to this chat automatically. "
                 "Now tell the Board in one or two lines what the team is doing. Don't do the steps yourself.")  # fmt: skip
    return " ".join(parts)


register(Tool(
    name="mission_start",
    description=(
        "Turn a request that needs more than one specialist into a team mission. List the steps, who does each (use "
        "exact names from your team; if nobody fits, call hire_agent first and pass its hire_request_id), and which "
        "earlier steps each one needs (depends_on). Independent steps run in parallel; dependent ones start when "
        "their inputs are ready; you combine everything at the end and the final answer is posted to the chat. Use it "
        "instead of creating separate tasks when the parts belong to one result."
    ),
    input_model=MissionInput, side_effect="write", handler=_mission,
    status=lambda a: f"Started mission: {a.title} ({len(a.steps)} steps)",
))  # fmt: skip


class TeamMessageInput(BaseModel):
    to: str = Field(description="Teammate's name")
    message: str = Field(max_length=4000, description="What you need or want to share (be specific)")


async def _team_message(ctx: ToolContext, args: TeamMessageInput) -> str:
    async with sessionmaker()() as db:
        sender = await db.get(Agent, ctx.agent_id)
        target = (await db.execute(select(Agent).where(Agent.name == args.to.strip()))).scalars().first()
        if target is None or target.status == AgentStatus.terminated:
            raise ToolError(f"No teammate called {args.to!r} (see team_list).")
        if target.id == ctx.agent_id:
            raise ToolError("That's you.")
        task_note = f" (about task #{ctx.task_id})" if ctx.task_id else ""
        await notify(db, target.id, InboxKind.message, f"Message from {sender.name if sender else 'a teammate'}{task_note}: {args.message}",
                     ref_id=ctx.task_id)  # fmt: skip
        await commit_and_wake(db)
        name = target.name
    return f"Sent to {name}. They'll see it on their next run (it wakes them now)."


register(Tool(
    name="team_message",
    description="Send a message to a teammate (a question, an input they need, or something you found for them). It wakes them.",
    input_model=TeamMessageInput, side_effect="write", handler=_team_message, status=lambda a: f"Messaged {a.to}",
))  # fmt: skip
