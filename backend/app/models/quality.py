"""Phase C: connected apps (MCP servers), the skills library, feedback on answers, and quality checks (evals)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin, utcnow
from app.db.tenancy import CompanyScoped


class McpServer(CompanyScoped, TimestampMixin, Base):
    """A connected app reached over MCP. Secrets never live here: header/env values are `${ENV_VAR}` references to
    `.env`. `tools` caches the server's tool list; `policies` = tool name -> allow | ask | off."""

    __tablename__ = "mcp_server"
    __table_args__ = (UniqueConstraint("company_id", "slug", name="uq_mcp_server_company_slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(40))  # used in tool names: mcp__<slug>__<tool>
    label: Mapped[str] = mapped_column(String(120))
    transport: Mapped[str] = mapped_column(String(10), default="http")  # http | stdio
    url: Mapped[str | None] = mapped_column(String(500))
    command: Mapped[str | None] = mapped_column(String(300))
    args: Mapped[list[str]] = mapped_column(JSON, default=list)
    headers: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    env: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tools: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    policies: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text)
    refreshed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    # Sign-in the server says it needs (OAuth protected-resource metadata, RFC 9728), found on refresh: {} = none.
    auth: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # The signed-in account's tokens, encrypted (services/mcp_oauth.py). Never returned by the API.
    oauth_secret: Mapped[str | None] = mapped_column(Text)


class Skill(CompanyScoped, TimestampMixin, Base):
    """A reusable instruction pack (e.g. "Gujarati WhatsApp follow-up") attached to agents via `Agent.skills` (ids)."""

    __tablename__ = "skill"
    __table_args__ = (UniqueConstraint("company_id", "name", name="uq_skill_company_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(300), default="")
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # Company style guide: applies to every agent (brand voice, languages, formats), attached or not.
    company_wide: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(40), default="human")
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=utcnow, onupdate=utcnow)


class SkillVersion(TimestampMixin, Base):
    __tablename__ = "skill_version"
    __table_args__ = (UniqueConstraint("skill_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skill.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    instructions: Mapped[str] = mapped_column(Text)
    test_inputs: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{"name", "input"}]
    last_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{"name", "output", "at", "error"}]
    changed_by: Mapped[str] = mapped_column(String(40), default="human")
    note: Mapped[str] = mapped_column(String(300), default="")


class Feedback(CompanyScoped, TimestampMixin, Base):
    """👍/👎 on an agent's chat answer. A 👎 (or a 👍 with a comment) becomes a lesson in the agent's memory."""

    __tablename__ = "feedback"
    __table_args__ = (UniqueConstraint("message_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("message.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    rating: Mapped[int] = mapped_column(Integer)  # 1 | -1
    comment: Mapped[str] = mapped_column(Text, default="")
    lesson: Mapped[str] = mapped_column(Text, default="")


class EvalCase(CompanyScoped, TimestampMixin, Base):
    """A saved test task for an agent: the prompt and what a good answer must do."""

    __tablename__ = "eval_case"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    prompt: Mapped[str] = mapped_column(Text)
    criteria: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(40), default="human")


class EvalRun(TimestampMixin, Base):
    """One run of a check: the agent's answer (read-only tools only) and the judge's score."""

    __tablename__ = "eval_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("eval_case.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    agent_version: Mapped[int | None] = mapped_column(Integer)  # AgentRevision version it ran against
    status: Mapped[str] = mapped_column(String(10), default="running")  # running | done | error
    output: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[int | None] = mapped_column(Integer)  # 0-10
    passed: Mapped[bool | None] = mapped_column(Boolean)
    notes: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
