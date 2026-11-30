"""Leads: public business contacts found by the Lead Hunter or imported by staff (no personal data)."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin, utcnow
from app.db.tenancy import CompanyScoped


class LeadStatus(str, enum.Enum):
    new = "new"
    drafted = "drafted"  # an outreach message is waiting in Approvals
    contacted = "contacted"
    replied = "replied"
    meeting = "meeting"
    proposal_sent = "proposal_sent"
    won = "won"
    lost = "lost"


class Lead(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "lead"
    __table_args__ = (UniqueConstraint("company_id", "website_key", name="uq_lead_company_website"),
                      UniqueConstraint("company_id", "phone_key", name="uq_lead_company_phone"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company: Mapped[str] = mapped_column(String(200), index=True)
    industry: Mapped[str | None] = mapped_column(String(100), index=True)
    city: Mapped[str | None] = mapped_column(String(100), index=True)
    website: Mapped[str | None] = mapped_column(String(300))
    phone: Mapped[str | None] = mapped_column(String(40))  # public business number only
    email: Mapped[str | None] = mapped_column(String(254))  # public business address only
    source_url: Mapped[str | None] = mapped_column(String(500))
    fit_score: Mapped[int | None] = mapped_column(Integer)  # 1-10
    fit_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[LeadStatus] = mapped_column(Enum(LeadStatus, native_enum=False, length=20), default=LeadStatus.new, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    created_by: Mapped[str] = mapped_column(String(40), default="human")  # "agent:<id>" | "user:<id>"
    last_contacted_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    last_inbound_at: Mapped[datetime | None] = mapped_column(AwareDateTime())  # their last message (WhatsApp 24 h window)
    # Follow-up sequence: messages sent since their last reply, and when the next follow-up is due (None = none).
    followup_step: Mapped[int] = mapped_column(Integer, default=0)
    next_followup_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), index=True)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=utcnow, onupdate=utcnow)
    # Dedupe keys (NULLs don't collide in a unique index on Postgres or SQLite).
    website_key: Mapped[str | None] = mapped_column(String(200))
    phone_key: Mapped[str | None] = mapped_column(String(20))
    name_key: Mapped[str] = mapped_column(String(300), index=True)  # normalised company|city, for leads with no web/phone
