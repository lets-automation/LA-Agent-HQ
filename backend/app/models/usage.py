"""LLM usage ledger: one row per model call, written by the gateway."""

from __future__ import annotations

from sqlalchemy import Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.db.tenancy import CompanyScoped


class LLMUsage(CompanyScoped, TimestampMixin, Base):
    """`created_at` is the call time. task/run/conversation ids are plain ints: cost history outlives deletions."""

    __tablename__ = "llm_usage"
    # The budget guard sums this month's cost per company/agent before every model call.
    __table_args__ = (Index("ix_llm_usage_created_at", "created_at"), Index("ix_llm_usage_company_created", "company_id", "created_at"),
                      Index("ix_llm_usage_agent_created", "agent_id", "created_at"))  # fmt: skip

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="SET NULL"), index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, index=True)
    conversation_id: Mapped[int | None] = mapped_column(Integer, index=True)
    purpose: Mapped[str] = mapped_column(String(40), default="chat")  # chat | title | task | heartbeat | ...
    model: Mapped[str] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    web_searches: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)  # wall time of the model call (run timeline)
