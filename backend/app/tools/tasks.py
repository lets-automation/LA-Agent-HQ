"""Work tools: goals, tasks, comments, deliverables, and reporting to / asking the Board."""

from __future__ import annotations

from datetime import datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.config import get_settings
from app.db.session import sessionmaker
from app.models import (
    Agent,
    AgentStatus,
    Deliverable,
    DeliverableKind,
    Goal,
    GoalKind,
    Task,
    TaskPriority,
    TaskStatus,
)
from app.runtime.queue import commit_and_wake
from app.services import tasks as task_svc
from app.services.board import post_to_board
from app.tools.base import Tool, ToolContext, ToolError, register

StatusName = Literal["backlog", "todo", "in_progress", "review", "done", "blocked"]


async def _agent_named(db: object, name: str) -> Agent:
    q = select(Agent).where(func.lower(Agent.name) == name.strip().lower(), Agent.status != AgentStatus.terminated)
    agent = (await db.execute(q)).scalars().first()  # type: ignore[attr-defined]
    if agent is None:
        raise ToolError(f"No agent called {name!r}. Use the exact name from the org chart.")
    return agent


async def _task(db: object, task_id: int) -> Task:
    task = await db.get(Task, task_id)  # type: ignore[attr-defined]
    if task is None:
        raise ToolError(f"Task #{task_id} doesn't exist.")
    return task


def _due(date: str | None) -> datetime | None:
    if not date:
        return None
    try:
        d = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ToolError("due_date must look like 2026-10-31.") from exc
    return datetime.combine(d, time(18, 0), tzinfo=ZoneInfo(get_settings().timezone))


# --- goal_create ------------------------------------------------------------------------------------------------


class GoalInput(BaseModel):
    title: str = Field(max_length=200)
    description: str = ""
    kind: Literal["goal", "project"] = Field(default="goal", description="goal = outcome; project = concrete piece of work under a goal")
    parent_goal_id: int | None = Field(default=None, description="For a project: the goal it belongs to")


async def _goal_create(ctx: ToolContext, args: GoalInput) -> str:
    async with sessionmaker()() as db:
        if args.parent_goal_id is not None and await db.get(Goal, args.parent_goal_id) is None:
            raise ToolError(f"Goal #{args.parent_goal_id} doesn't exist.")
        g = Goal(title=args.title, description=args.description, kind=GoalKind(args.kind), parent_id=args.parent_goal_id,
                 owner_agent_id=ctx.agent_id)  # fmt: skip
        db.add(g)
        await db.commit()
        return f"Created {args.kind} #{g.id}: {g.title}"


# --- task_create / task_assign ----------------------------------------------------------------------------------


class TaskCreateInput(BaseModel):
    title: str = Field(max_length=300, description="Short imperative title")
    description: str = Field(description="What to do, the expected deliverable, and the quality bar")
    assignee: str | None = Field(default=None, description="Agent name to assign now (or null to leave in backlog)")
    goal_id: int | None = Field(default=None, description="Goal or project this task serves")
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    due_date: str | None = Field(default=None, description="YYYY-MM-DD")


async def _task_create(ctx: ToolContext, args: TaskCreateInput) -> str:
    async with sessionmaker()() as db:
        assignee = await _agent_named(db, args.assignee) if args.assignee else None
        if assignee and not await task_svc.can_assign(db, ctx.agent_id, assignee.id):
            raise ToolError(f"You can only assign work to agents who report to you; {assignee.name} doesn't.")
        try:
            task = await task_svc.create_task(
                db, title=args.title, description=args.description, created_by=f"agent:{ctx.agent_id}",
                goal_id=args.goal_id, assignee_id=assignee.id if assignee else None,
                priority=TaskPriority(args.priority), due_at=_due(args.due_date), conversation_id=ctx.conversation_id,
            )  # fmt: skip
        except task_svc.TaskRuleError as exc:
            raise ToolError(str(exc)) from exc
        await commit_and_wake(db)
        task_id = task.id
    await ctx.card({"kind": "task", "task_id": task_id, "title": args.title})
    who = f"assigned to {assignee.name}" if assignee else "in the backlog"
    return f"Created task #{task_id} ({who})."


class TaskAssignInput(BaseModel):
    task_id: int
    assignee: str = Field(description="Agent name")


async def _task_assign(ctx: ToolContext, args: TaskAssignInput) -> str:
    async with sessionmaker()() as db:
        task = await _task(db, args.task_id)
        assignee = await _agent_named(db, args.assignee)
        if not await task_svc.can_assign(db, ctx.agent_id, assignee.id):
            raise ToolError(f"You can only assign work to agents who report to you; {assignee.name} doesn't.")
        await task_svc.assign(db, task, assignee.id, by=await task_svc.actor_name(db, f"agent:{ctx.agent_id}"))
        await commit_and_wake(db)
    return f"Task #{args.task_id} assigned to {assignee.name}."


# --- task_update / task_comment / task_list ---------------------------------------------------------------------


class TaskUpdateInput(BaseModel):
    task_id: int
    status: StatusName | None = Field(default=None, description="review = finished, waiting for the requester; done = accepted")
    result_summary: str | None = Field(default=None, description="2-4 sentences: what you delivered and key findings")


async def _task_update(ctx: ToolContext, args: TaskUpdateInput) -> str:
    async with sessionmaker()() as db:
        task = await _task(db, args.task_id)
        me = await db.get(Agent, ctx.agent_id)
        kind, creator = task_svc.parse_actor(task.created_by)
        allowed = task.assignee_agent_id == ctx.agent_id or (kind == "agent" and creator == ctx.agent_id) or (me and me.is_chief)
        if not allowed:
            raise ToolError("You can only update tasks assigned to you or that you created.")
        if args.status is None and not args.result_summary:
            raise ToolError("Give a status and/or a result_summary.")
        status = TaskStatus(args.status) if args.status else task.status
        await task_svc.set_status(db, task, status, result_summary=args.result_summary, actor_agent_id=ctx.agent_id)
        await commit_and_wake(db)
    return f"Task #{args.task_id} is now {status.value}."


class TaskCommentInput(BaseModel):
    task_id: int
    body: str = Field(description="Comment text (questions, progress, review feedback)")


async def _task_comment(ctx: ToolContext, args: TaskCommentInput) -> str:
    async with sessionmaker()() as db:
        task = await _task(db, args.task_id)
        await task_svc.add_comment(db, task, author_type="agent", author_id=ctx.agent_id, body=args.body)
        await commit_and_wake(db)
    return f"Comment added to task #{args.task_id}."


class TaskListInput(BaseModel):
    scope: Literal["mine", "created_by_me", "all"] = Field(default="mine")
    status: StatusName | Literal["open"] | None = Field(default="open", description="'open' = not done")


async def _task_list(ctx: ToolContext, args: TaskListInput) -> str:
    async with sessionmaker()() as db:
        q = select(Task).order_by(Task.id.desc()).limit(50)
        if args.scope == "mine":
            q = q.where(Task.assignee_agent_id == ctx.agent_id)
        elif args.scope == "created_by_me":
            q = q.where(Task.created_by == f"agent:{ctx.agent_id}")
        if args.status == "open":
            q = q.where(Task.status != TaskStatus.done)
        elif args.status:
            q = q.where(Task.status == TaskStatus(args.status))
        tasks = (await db.execute(q)).scalars().all()
        names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
        delivs = (await db.execute(select(Deliverable.task_id, Deliverable.id).where(Deliverable.task_id.in_([t.id for t in tasks])))).all()
    if not tasks:
        return "No matching tasks."
    by_task: dict[int, list[int]] = {}
    for tid, did in delivs:
        by_task.setdefault(tid, []).append(did)
    lines = []
    for t in tasks:
        who = names.get(t.assignee_agent_id, "unassigned") if t.assignee_agent_id else "unassigned"
        extra = f" — deliverables: {', '.join(f'#{d}' for d in by_task[t.id])}" if t.id in by_task else ""
        result = f"\n    result: {t.result_summary[:300]}" if t.result_summary else ""
        lines.append(f"#{t.id} [{t.status.value}] {t.title} ({who}, {t.priority.value}){extra}{result}")
    return "\n".join(lines)


# --- save_deliverable -------------------------------------------------------------------------------------------


class DeliverableInput(BaseModel):
    title: str = Field(max_length=300)
    content: str = Field(description="Markdown document, a URL (kind=link), or CSV text with a header row (kind=dataset)")
    kind: Literal["markdown", "link", "dataset"] = "markdown"
    task_id: int | None = Field(default=None, description="Task this deliverable belongs to")


async def _save_deliverable(ctx: ToolContext, args: DeliverableInput) -> str:
    async with sessionmaker()() as db:
        if args.task_id is not None:
            await _task(db, args.task_id)
        d = Deliverable(title=args.title, content=args.content, kind=DeliverableKind(args.kind),
                        task_id=args.task_id or ctx.task_id, agent_id=ctx.agent_id)  # fmt: skip
        db.add(d)
        await db.commit()
        deliverable_id = d.id
    await ctx.card({"kind": "deliverable", "deliverable_id": deliverable_id, "title": args.title})
    return f"Saved deliverable #{deliverable_id}: {args.title}"


# --- report_to_board / ask_board --------------------------------------------------------------------------------


class ReportInput(BaseModel):
    message: str = Field(description="Your report in Markdown: what was done, key results, next steps")
    deliverable_ids: list[int] = Field(default_factory=list, description="Deliverables to attach as cards")


async def _report_to_board(ctx: ToolContext, args: ReportInput) -> str:
    if ctx.live_chat:
        raise ToolError("You are already chatting with the Board — just answer in your reply.")
    async with sessionmaker()() as db:
        found = (await db.execute(select(Deliverable).where(Deliverable.id.in_(args.deliverable_ids)))).scalars().all()
        cards = [{"kind": "deliverable", "deliverable_id": d.id, "title": d.title} for d in found]
        agent = await db.get(Agent, ctx.agent_id)
        assert agent is not None
        msgs = await post_to_board(db, agent, args.message, cards=cards, conversation_id=ctx.conversation_id, run_id=ctx.run_id)
        await db.commit()
    await ctx.emit({"type": "board_message", "conversation_ids": [m.conversation_id for m in msgs]})
    return "Report posted to the Board's chat."


class AskInput(BaseModel):
    question: str = Field(description="A clear question with the options and your recommendation")


QUESTION_PREFIX = "**Question for the Board:**"  # the Today page finds open questions by this opening


async def _ask_board(ctx: ToolContext, args: AskInput) -> str:
    if ctx.live_chat:
        raise ToolError("You are already chatting with the Board — just ask in your reply.")
    async with sessionmaker()() as db:
        agent = await db.get(Agent, ctx.agent_id)
        assert agent is not None
        card = {"kind": "question", "question": args.question, "agent": agent.name}
        msgs = await post_to_board(db, agent, f"{QUESTION_PREFIX} {args.question}", cards=[card],
                                   conversation_id=ctx.conversation_id, run_id=ctx.run_id)  # fmt: skip
        await db.commit()
    await ctx.emit({"type": "board_message", "conversation_ids": [m.conversation_id for m in msgs]})
    return "Question posted to the Board's chat. Continue with other work; the answer will come as a chat message or comment."


register(Tool(name="goal_create", description="Create a company goal, or a project under a goal, to organise tasks.",
              input_model=GoalInput, side_effect="write", handler=_goal_create,
              status=lambda a: f"Created {a.kind}: {a.title}"))  # fmt: skip
register(Tool(name="task_create", description=(
    "Create a task with a clear deliverable and quality bar, optionally assigning it to an agent who reports to you. "
    "The assignee starts working on it automatically."),
              input_model=TaskCreateInput, side_effect="write", handler=_task_create,
              status=lambda a: f"Created task \"{a.title}\"" + (f" for {a.assignee}" if a.assignee else "")))  # fmt: skip
register(Tool(name="task_assign", description="Assign or re-assign an existing task to an agent who reports to you.",
              input_model=TaskAssignInput, side_effect="write", handler=_task_assign,
              status=lambda a: f"Assigned task #{a.task_id} to {a.assignee}"))  # fmt: skip
register(Tool(name="task_update", description=(
    "Update a task's status and/or result summary. When you finish assigned work set status 'review' with a "
    "result_summary; the requester is notified. Managers set 'done' after reviewing."),
              input_model=TaskUpdateInput, side_effect="write", handler=_task_update,
              status=lambda a: f"Task #{a.task_id} → {a.status}" if a.status else f"Updated task #{a.task_id}"))  # fmt: skip
register(Tool(name="task_comment", description="Comment on a task (questions, progress notes, review feedback).",
              input_model=TaskCommentInput, side_effect="write", handler=_task_comment,
              status=lambda a: f"Commented on task #{a.task_id}"))  # fmt: skip
register(Tool(name="task_list", description="List tasks (yours by default) with status, assignee, results and deliverable ids.",
              input_model=TaskListInput, side_effect="read", handler=_task_list,
              status=lambda a: "Checked the task list"))  # fmt: skip
register(Tool(name="save_deliverable", description=(
    "Save a finished piece of work (Markdown report/draft, a link, or a CSV dataset) so the Board can open and "
    "download it (Word/Excel). Attach it to the task you're working on."),
              input_model=DeliverableInput, side_effect="write", handler=_save_deliverable,
              status=lambda a: f"Saved deliverable: {a.title}"))  # fmt: skip
register(Tool(name="report_to_board", description=(
    "Post a report into the Board's chat (outside a live chat), e.g. when all tasks for a Board request are done. "
    "Attach the deliverables."),
              input_model=ReportInput, side_effect="write", handler=_report_to_board,
              status=lambda a: "Reported to the Board"))  # fmt: skip
register(Tool(name="ask_board", description="Ask the Board a question that only they can decide (money, clients, strategy).",
              input_model=AskInput, side_effect="write", handler=_ask_board,
              status=lambda a: "Asked the Board a question"))  # fmt: skip

