"""Agents: the Chief and the specialists it manages."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class AgentStatus(str, enum.Enum):
    active = "active"
    paused = "paused"
    terminated = "terminated"


class Agent(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "agent"
    __table_args__ = (UniqueConstraint("company_id", "name", name="uq_agent_company_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(120), default="")
    role_description: Mapped[str] = mapped_column(Text, default="")
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(80))
    # NULL = reports to the Board (the human).
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    tools: Mapped[list[str]] = mapped_column(JSON, default=list)
    skills: Mapped[list[int]] = mapped_column(JSON, default=list)  # Skill ids (services/skills.py)
    heartbeat_cron: Mapped[str | None] = mapped_column(String(100))
    # [{name, cron, instruction}] scheduled jobs; a due duty counts as work for the heartbeat.
    duties: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Standing checklist (markdown) the agent works through on every heartbeat (counts as a due duty when set).
    heartbeat_checklist: Mapped[str] = mapped_column(Text, default="")
    monthly_budget_usd: Mapped[float] = mapped_column(Float, default=10.0)
    status: Mapped[AgentStatus] = mapped_column(Enum(AgentStatus, native_enum=False, length=20), default=AgentStatus.active)
    is_chief: Mapped[bool] = mapped_column(Boolean, default=False)
    avatar: Mapped[str] = mapped_column(String(16), default="🤖")
    # "seed" | "human:<user_id>" | "agent:<agent_id>"
    created_by: Mapped[str] = mapped_column(String(40), default="human")
    last_run_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
