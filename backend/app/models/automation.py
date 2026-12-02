"""Group D: watchers (page/feed change monitors), deep-research jobs, and Board chat channels (Slack/Discord/WhatsApp)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class Watcher(CompanyScoped, TimestampMixin, Base):
    """Checks a public page or feed every N minutes (no AI call) and acts when it changes."""

    __tablename__ = "watcher"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(1000))
    every_minutes: Mapped[int] = mapped_column(Integer, default=60)
    condition: Mapped[str] = mapped_column(String(20), default="change")  # change | contains | missing
    keyword: Mapped[str] = mapped_column(String(200), default="")
    action: Mapped[str] = mapped_column(String(20), default="alert")  # alert | task
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))
    instruction: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_hash: Mapped[str | None] = mapped_column(String(64))
    last_text: Mapped[str] = mapped_column(Text, default="")
    last_checked_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), index=True)
    last_changed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    last_error: Mapped[str | None] = mapped_column(Text)
    fired: Mapped[int] = mapped_column(Integer, default=0)


class ResearchJob(CompanyScoped, TimestampMixin, Base):
    """Deep research: several researchers take different angles in parallel, findings are compared, the lead writes
    one sourced report (saved as a deliverable and posted to the chat)."""

    __tablename__ = "research_job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="planning")  # planning | researching | comparing | writing | done | failed
    lead_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))
    researcher_agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversation.id", ondelete="SET NULL"))
    angles: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{"angle", "status", "findings"}]
    comparison: Mapped[str] = mapped_column(Text, default="")
    report: Mapped[str] = mapped_column(Text, default="")
    deliverable_id: Mapped[int | None] = mapped_column(ForeignKey("deliverable.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(AwareDateTime())


class ChannelLink(TimestampMixin, Base):
    """A Board member's chat on Slack / Discord / WhatsApp (like TelegramLink): who they are, which agent they talk to."""

    __tablename__ = "channel_link"
    __table_args__ = (UniqueConstraint("channel", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(String(20))  # slack | discord | whatsapp
    external_id: Mapped[str] = mapped_column(String(120))  # Slack user id / Discord user id / WhatsApp number key
    reply_to: Mapped[str] = mapped_column(String(200), default="")  # Slack DM channel / Discord DM channel / phone
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversation.id", ondelete="SET NULL"))
