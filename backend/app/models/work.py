"""Work: goal tree (mission -> goals -> projects), tasks, comments, deliverables, and agent runs."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Enum, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin, utcnow
from app.db.tenancy import CompanyScoped


class GoalKind(str, enum.Enum):
    goal = "goal"
    project = "project"


class GoalStatus(str, enum.Enum):
    active = "active"
    done = "done"
    dropped = "dropped"


class Goal(CompanyScoped, TimestampMixin, Base):
    """A goal (or a project under a goal). Roots sit directly under the company mission."""

    __tablename__ = "goal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("goal.id", ondelete="SET NULL"), index=True)
    kind: Mapped[GoalKind] = mapped_column(Enum(GoalKind, native_enum=False, length=20), default=GoalKind.goal)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    owner_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))
    status: Mapped[GoalStatus] = mapped_column(Enum(GoalStatus, native_enum=False, length=20), default=GoalStatus.active)


class TaskStatus(str, enum.Enum):
    backlog = "backlog"
    todo = "todo"
    in_progress = "in_progress"
    review = "review"
    done = "done"
    blocked = "blocked"


class TaskPriority(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"
    urgent = "urgent"


class Task(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "task"
    __table_args__ = (Index("ix_task_assignee_status", "assignee_agent_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    goal_id: Mapped[int | None] = mapped_column(ForeignKey("goal.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    assignee_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    # "user:<id>" | "agent:<id>"
    created_by: Mapped[str] = mapped_column(String(40))
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus, native_enum=False, length=20), default=TaskStatus.todo, index=True)
    priority: Mapped[TaskPriority] = mapped_column(Enum(TaskPriority, native_enum=False, length=20), default=TaskPriority.medium)
    due_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    result_summary: Mapped[str] = mapped_column(Text, default="")
    # Chat the request came from: the Chief reports results back there.
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversation.id", ondelete="SET NULL"))
    # External work linked to the task, e.g. [{"label": "Claude Code session", "url": "https://claude.ai/code/…"}]
    links: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    routine_id: Mapped[int | None] = mapped_column(ForeignKey("routine.id", ondelete="SET NULL"), index=True)
    # Missions: the mission this step belongs to, the steps (task ids) it waits for, and a pending hire it waits for.
    mission_id: Mapped[int | None] = mapped_column(ForeignKey("mission.id", ondelete="SET NULL"), index=True)
    depends_on: Mapped[list[int]] = mapped_column(JSON, default=list)
    waiting_hire_id: Mapped[int | None] = mapped_column(ForeignKey("hire_request.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=utcnow, onupdate=utcnow)


class TaskComment(TimestampMixin, Base):
    __tablename__ = "task_comment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), index=True)
    author_type: Mapped[str] = mapped_column(String(10))  # agent | user
    author_id: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)


class DeliverableKind(str, enum.Enum):
    markdown = "markdown"
    file = "file"
    link = "link"
    dataset = "dataset"
    slides = "slides"  # JSON deck -> PowerPoint download


class Deliverable(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "deliverable"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="SET NULL"), index=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    kind: Mapped[DeliverableKind] = mapped_column(Enum(DeliverableKind, native_enum=False, length=20))
    title: Mapped[str] = mapped_column(String(300))
    # markdown text / URL / CSV text for datasets; files use `path` (relative to FILES_DIR)
    content: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # e.g. a dataset's chart {"type", "x", "y", "title"}


class RunStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    skipped = "skipped"


class Run(CompanyScoped, TimestampMixin, Base):
    """One agent work session: a chat turn, a task, an inbox check, a scheduled duty."""

    __tablename__ = "run"
    # Hourly run cap, health, attention and reports filter runs by agent/status over time.
    __table_args__ = (Index("ix_run_agent_created", "agent_id", "created_at"), Index("ix_run_status_created", "status", "created_at"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(20))  # chat | task | inbox | heartbeat | duty | manual
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus, native_enum=False, length=20), default=RunStatus.queued, index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="SET NULL"), index=True)
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversation.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text, default="")  # why it was queued (duty instruction, manual request…)
    started_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    steps_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text)
    # Self-healing: which try this is, and when a failed run will be retried (None = no retry pending).
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    retry_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), index=True)
    # Inbox items this run took (marked read); put back if it fails or is interrupted (runtime/recovery.py).
    inbox_ids: Mapped[list[int]] = mapped_column(JSON, default=list)


class Mission(CompanyScoped, TimestampMixin, Base):
    """One request from the Board, split by the Chief into steps (tasks with `mission_id`) that specialists work on
    in parallel / in order; when all are finished the Chief combines the results into `final_output` and posts it
    to the chat the mission came from."""

    __tablename__ = "mission"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    brief: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | synthesizing | done | cancelled
    lead_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversation.id", ondelete="SET NULL"))
    created_by: Mapped[str] = mapped_column(String(40), default="human")
    final_output: Mapped[str] = mapped_column(Text, default="")
    finished_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    # Review gate: the Chief checks each step's result before later steps use it (and sends weak work back).
    review_gate: Mapped[bool] = mapped_column(Boolean, default=True)
    reviews: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # task id -> {"attempts", "last"}
