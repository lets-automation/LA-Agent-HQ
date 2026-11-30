"""Knowledge base (documents -> embedded chunks) and memory notes (company-wide and per agent)."""

from __future__ import annotations

import enum
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin, utcnow
from app.db.tenancy import CompanyScoped

EMBED_DIM = 384
# pgvector on Postgres (searched with <=> in SQL); a JSON list elsewhere (SQLite dev/tests, cosine in Python).
VectorType = JSON().with_variant(Vector(EMBED_DIM), "postgresql")


class DocStatus(str, enum.Enum):
    processing = "processing"
    ready = "ready"
    failed = "failed"


class KnowledgeDoc(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "knowledge_doc"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(120))
    path: Mapped[str] = mapped_column(String(500))  # relative to FILES_DIR
    size: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[DocStatus] = mapped_column(Enum(DocStatus, native_enum=False, length=20), default=DocStatus.processing)
    error: Mapped[str | None] = mapped_column(Text)
    chars: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedder: Mapped[str] = mapped_column(String(20), default="")  # which embedder indexed it (e5 | hash)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunk"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("knowledge_doc.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(VectorType)


class MemoryScope(str, enum.Enum):
    company = "company"
    agent = "agent"


class Memory(CompanyScoped, TimestampMixin, Base):
    """A short note. Company notes reach every agent; agent notes only their owner."""

    __tablename__ = "memory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[MemoryScope] = mapped_column(Enum(MemoryScope, native_enum=False, length=20), index=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(200))  # short title
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="human")  # human | agent | lesson
    task_id: Mapped[int | None] = mapped_column(Integer)  # for lessons: the task it was learned from
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=utcnow, onupdate=utcnow)
