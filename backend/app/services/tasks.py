"""Task rules shared by the API, the task tools and the runner. Callers finish with `commit_and_wake(db)`."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenancy
from app.models import Agent, AgentStatus, Goal, InboxKind, LLMUsage, Task, TaskComment, TaskPriority, TaskStatus
from app.services.agents import notify

OPEN_STATUSES = (TaskStatus.backlog, TaskStatus.todo, TaskStatus.in_progress, TaskStatus.blocked)


class TaskRuleError(ValueError):
    """User/agent-facing message."""


def parse_actor(created_by: str) -> tuple[str, int | None]:
    kind, _, ident = created_by.partition(":")
    return kind, int(ident) if ident.isdigit() else None


async def goal_chain(db: AsyncSession, goal_id: int | None) -> list[dict[str, Any]]:
    """[mission, goal, project, …] from the top down."""
    chain: list[dict[str, Any]] = []
    seen: set[int] = set()
    while goal_id is not None and goal_id not in seen:
        seen.add(goal_id)
        g = await db.get(Goal, goal_id)
        if g is None:
            break
        chain.append({"id": g.id, "kind": g.kind.value, "title": g.title})
        goal_id = g.parent_id
    company = await tenancy.current_row(db)
    mission = [{"id": None, "kind": "mission", "title": company.mission}] if company else []
    return mission + chain[::-1]


async def can_assign(db: AsyncSession, assigner_id: int, assignee_id: int) -> bool:
    """The Chief may assign anyone; others only themselves or agents below them in the org chart."""
    assigner = await db.get(Agent, assigner_id)
    if assigner is None:
        return False
    if assigner.is_chief or assigner_id == assignee_id:
        return True
    cur = await db.get(Agent, assignee_id)
    seen: set[int] = set()
    while cur is not None and cur.manager_id is not None and cur.id not in seen:
        seen.add(cur.id)
        if cur.manager_id == assigner_id:
            return True
        cur = await db.get(Agent, cur.manager_id)
    return False


async def _active_agent(db: AsyncSession, agent_id: int) -> Agent:
    a = await db.get(Agent, agent_id)
    if a is None or a.status == AgentStatus.terminated:
        raise TaskRuleError("That agent doesn't exist.")
    return a


async def create_task(
    db: AsyncSession,
    *,
    title: str,
    created_by: str,
    description: str = "",
    goal_id: int | None = None,
    assignee_id: int | None = None,
    priority: TaskPriority = TaskPriority.medium,
    due_at: datetime | None = None,
    conversation_id: int | None = None,
) -> Task:
    if goal_id is not None and await db.get(Goal, goal_id) is None:
        raise TaskRuleError(f"Goal #{goal_id} doesn't exist.")
    task = Task(title=title.strip()[:300], description=description.strip(), created_by=created_by, goal_id=goal_id,
                priority=priority, due_at=due_at, conversation_id=conversation_id, status=TaskStatus.backlog)  # fmt: skip
    db.add(task)
    await db.flush()
    if assignee_id is not None:
        await assign(db, task, assignee_id, by=await actor_name(db, created_by))
    return task


async def assign(db: AsyncSession, task: Task, assignee_id: int, *, by: str) -> Agent:
    """Assign (or re-assign) and wake the assignee."""
    agent = await _active_agent(db, assignee_id)
    task.assignee_agent_id = agent.id
    if task.status in (TaskStatus.backlog, TaskStatus.done):
        task.status = TaskStatus.todo
    await notify(db, agent.id, InboxKind.task_assigned, f"New task #{task.id} from {by}: {task.title}", ref_id=task.id)
    return agent


async def actor_name(db: AsyncSession, created_by: str) -> str:
    kind, ident = parse_actor(created_by)
    if kind == "agent" and ident is not None:
        a = await db.get(Agent, ident)
        return a.name if a else "an agent"
    if kind == "routine":
        return "a routine"
    if kind == "system":
        return {"whatsapp": "an incoming WhatsApp message", "followups": "the follow-up schedule"}.get(created_by.partition(":")[2], "the system")
    return "the Board"


async def set_status(
    db: AsyncSession, task: Task, status: TaskStatus, *, result_summary: str | None = None, actor_agent_id: int | None = None
) -> None:
    """Change status; results (review/done/blocked) are reported to the agent that created the task."""
    task.status = status
    if result_summary:
        task.result_summary = result_summary.strip()
    if status == TaskStatus.done:  # the assignee gets a short "lessons learned" note (after commit)
        db.info.setdefault("lessons", set()).add(task.id)
    if task.mission_id:  # mission steps: the mission engine starts what's next / the Chief's final combine
        from app.services import missions  # local: missions imports this module

        await missions.on_step_status(db, task)
        return
    if status not in (TaskStatus.review, TaskStatus.done, TaskStatus.blocked):
        return
    kind, creator_id = parse_actor(task.created_by)
    if kind != "agent" or creator_id is None or creator_id == actor_agent_id:
        return
    who = (await db.get(Agent, task.assignee_agent_id)) if task.assignee_agent_id else None
    verb = {"review": "is ready for your review", "done": "is done", "blocked": "is BLOCKED"}[status.value]
    summary = f"\nResult: {task.result_summary}" if task.result_summary else ""
    await notify(db, creator_id, InboxKind.comment,
                 f"Task #{task.id} \"{task.title}\" {verb} ({who.name if who else 'unassigned'}).{summary}", ref_id=task.id)  # fmt: skip


async def add_comment(db: AsyncSession, task: Task, *, author_type: str, author_id: int, body: str) -> TaskComment:
    """Post a comment; the assignee (and the creating agent) hear about it unless they wrote it."""
    c = TaskComment(task_id=task.id, author_type=author_type, author_id=author_id, body=body.strip())
    db.add(c)
    await db.flush()
    if author_type == "agent":
        a = await db.get(Agent, author_id)
        author = a.name if a else "An agent"
    elif author_type == "system":
        author = "An update"
    else:
        author = "The Board"
    targets: set[int] = set()
    if task.assignee_agent_id:
        targets.add(task.assignee_agent_id)
    kind, creator_id = parse_actor(task.created_by)
    if kind == "agent" and creator_id is not None:
        targets.add(creator_id)
    if author_type == "agent":
        targets.discard(author_id)
    for agent_id in targets:
        await notify(db, agent_id, InboxKind.comment, f"{author} commented on task #{task.id} \"{task.title}\": {c.body}", ref_id=task.id)
    return c


async def task_costs(db: AsyncSession, task_ids: list[int]) -> dict[int, float]:
    if not task_ids:
        return {}
    rows = await db.execute(select(LLMUsage.task_id, func.sum(LLMUsage.cost_usd)).where(LLMUsage.task_id.in_(task_ids)).group_by(LLMUsage.task_id))
    return {tid: float(c or 0) for tid, c in rows.all()}
