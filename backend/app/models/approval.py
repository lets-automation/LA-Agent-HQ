"""External actions waiting for the Board (send WhatsApp/email, post, write-API calls, Claude Code)."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class ApprovalStatus(str, enum.Enum):
    pending = "pending"
    executing = "executing"  # approved; the action is being performed right now (claimed atomically, see services.approvals)
    rejected = "rejected"
    executed = "executed"  # approved and performed successfully
    failed = "failed"  # approved but performing it failed


class Approval(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "approval"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    run_id: Mapped[int | None] = mapped_column(Integer)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="SET NULL"))
    conversation_id: Mapped[int | None] = mapped_column(Integer)
    action_type: Mapped[str] = mapped_column(String(60))  # the tool name, e.g. send_whatsapp
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # the tool input (editable by the Board)
    preview: Mapped[str] = mapped_column(Text, default="")  # human-readable summary of what will happen
    status: Mapped[ApprovalStatus] = mapped_column(Enum(ApprovalStatus, native_enum=False, length=20), default=ApprovalStatus.pending, index=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    comment: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(Text, default="")  # what happened when it was performed
