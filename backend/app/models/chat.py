"""Chats with agents, their messages, and files uploaded into chats."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AwareDateTime, Base, TimestampMixin, utcnow
from app.db.tenancy import CompanyScoped


class Conversation(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "conversation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="New chat")
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=utcnow, index=True)


class Message(TimestampMixin, Base):
    __tablename__ = "message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversation.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    # [{id, filename, mime, size}] for user messages
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Tool activity shown as collapsible steps: [{tool, summary, status}]
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Inline cards: [{kind, ...}] e.g. hire proposal, task created, deliverable ready
    cards: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="complete")  # streaming | complete | error
    error: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    run_id: Mapped[int | None] = mapped_column(Integer)


class UploadedFile(CompanyScoped, TimestampMixin, Base):
    __tablename__ = "uploaded_file"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(120))
    size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(500))  # relative to FILES_DIR
    text: Mapped[str | None] = mapped_column(Text)  # extracted text (pdf/docx/xlsx/txt)
