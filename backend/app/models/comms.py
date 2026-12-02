"""Two-way channels: the conversation log with each lead, Telegram links for the Board, and routines."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class LeadMessage(TimestampMixin, Base):
    """One message to or from a lead (WhatsApp / email). `external_id` dedupes webhook retries."""

    __tablename__ = "lead_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("lead.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))  # whatsapp | email
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    body: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(String(200), unique=True)
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("approval.id", ondelete="SET NULL"))


class TelegramLink(TimestampMixin, Base):
    """A Board member's Telegram chat, linked from Settings (alerts, approvals, chat with the Chief)."""

    __tablename__ = "telegram_link"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), unique=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(String(100))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversation.id", ondelete="SET NULL"))  # current chat
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))  # who they talk to (None = the Chief)


class Routine(CompanyScoped, TimestampMixin, Base):
    """Recurring or triggered work: each firing creates a tracked task (`Task.routine_id`) for `agent_id`."""

    __tablename__ = "routine"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    instruction: Mapped[str] = mapped_column(Text)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    cron: Mapped[str | None] = mapped_column(String(100))  # IST, 5 fields; empty = webhook/manual only
    webhook_token: Mapped[str | None] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    skip_if_open: Mapped[bool] = mapped_column(Boolean, default=True)  # don't pile up while the last one is open
    priority: Mapped[str] = mapped_column(String(10), default="medium")
    goal_id: Mapped[int | None] = mapped_column(ForeignKey("goal.id", ondelete="SET NULL"))
    created_by: Mapped[str] = mapped_column(String(40), default="human")
    last_fired_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
