"""Operations: agent config history (rollback) and Board alerts (budget, plan limits, engine fallback)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class AgentRevision(TimestampMixin, Base):
    """One saved version of an agent's editable config. `snapshot` = full config after the change."""

    __tablename__ = "agent_revision"
    __table_args__ = (UniqueConstraint("agent_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    changed_by: Mapped[str] = mapped_column(String(40))  # user:<id> | agent:<id> | system
    reason: Mapped[str] = mapped_column(Text, default="")
    changes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # field -> {"old", "new"}
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Alert(CompanyScoped, TimestampMixin, Base):
    """Something the Board should notice. `key` dedupes (e.g. budget:company:2026-11:80 fires once)."""

    __tablename__ = "alert"
    __table_args__ = (UniqueConstraint("company_id", "key", name="uq_alert_company_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))  # budget | plan_limit | engine
    level: Mapped[str] = mapped_column(String(20), default="warning")  # info | warning | critical
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str | None] = mapped_column(String(300))
    read_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    # Removed from the bell by a person. The row stays so the dedupe key keeps the same alert from coming back.
    dismissed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
