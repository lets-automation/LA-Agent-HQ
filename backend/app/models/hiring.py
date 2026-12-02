"""Hire proposals (need the Board's approval) and agent inboxes."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Enum, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class HireStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class HireRequest(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "hire_request"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # NULL = proposed by a human (from the UI)
    proposed_by_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    # {name, title, role_description, system_prompt, model, tools, heartbeat_cron, monthly_budget_usd, manager_id}
    spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[HireStatus] = mapped_column(Enum(HireStatus, native_enum=False, length=20), default=HireStatus.pending, index=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    comment: Mapped[str] = mapped_column(Text, default="")
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))  # the hired agent
    conversation_id: Mapped[int | None] = mapped_column(Integer)  # chat where the proposal card was shown


class InboxKind(str, enum.Enum):
    task_assigned = "task_assigned"
    comment = "comment"
    message = "message"
    approval_result = "approval_result"
    schedule = "schedule"


class InboxItem(CompanyScoped, TimestampMixin, Base):
    """Something an agent should look at on its next run. Unread items wake the agent at its heartbeat."""

    __tablename__ = "inbox_item"
    __table_args__ = (Index("ix_inbox_item_agent_read", "agent_id", "read"),)  # "unread for this agent" on every heartbeat

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    kind: Mapped[InboxKind] = mapped_column(Enum(InboxKind, native_enum=False, length=30))
    ref_id: Mapped[int | None] = mapped_column(Integer)  # task / hire / approval id depending on kind
    body: Mapped[str] = mapped_column(Text, default="")
    read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
