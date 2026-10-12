"""Knowledge & memory tools: search our own documents; read/write memory notes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.db.session import sessionmaker
from app.models import Agent, Memory, MemoryScope
from app.rag.store import format_hits, search
from app.tools.base import Tool, ToolContext, ToolError, register


class SearchInput(BaseModel):
    query: str = Field(description="What you need, e.g. 'WhatsApp chatbot pricing' or 'textile case study results'")
    k: int = Field(default=5, ge=1, le=10)


async def _search(_ctx: ToolContext, args: SearchInput) -> str:
    return format_hits(await search(args.query, args.k)) + "\n\nCite sources as [source: <title>]."


class MemoryReadInput(BaseModel):
    scope: Literal["mine", "company", "all"] = "all"
    query: str = Field(default="", description="Optional keyword filter")


async def _memory_read(ctx: ToolContext, args: MemoryReadInput) -> str:
    async with sessionmaker()() as db:
        q = select(Memory).order_by(Memory.updated_at.desc()).limit(40)
        if args.scope == "mine":
            q = q.where(Memory.scope == MemoryScope.agent, Memory.agent_id == ctx.agent_id)
        elif args.scope == "company":
            q = q.where(Memory.scope == MemoryScope.company)
        else:
            q = q.where(or_(Memory.scope == MemoryScope.company, Memory.agent_id == ctx.agent_id))
        if args.query.strip():
            like = f"%{args.query.strip()}%"
            q = q.where(or_(Memory.key.ilike(like), Memory.content.ilike(like)))
        notes = (await db.execute(q)).scalars().all()
    if not notes:
        return "No matching notes."
    return "\n".join(f"#{n.id} [{n.scope.value}] {n.key}: {n.content}" for n in notes)


class MemoryWriteInput(BaseModel):
    key: str = Field(max_length=200, description="Short title, e.g. 'Kiran Gems prefers WhatsApp over email'")
    content: str = Field(max_length=2000, description="The fact, preference or lesson (1-3 sentences)")
    scope: Literal["mine", "company"] = Field(default="mine", description="company = every agent sees it (Chief only)")


async def _memory_write(ctx: ToolContext, args: MemoryWriteInput) -> str:
    async with sessionmaker()() as db:
        agent = await db.get(Agent, ctx.agent_id)
        if args.scope == "company" and not (agent and agent.is_chief):
            raise ToolError("Only the Chief writes company memory. Save it as your own note, or tell the Chief.")
        scope = MemoryScope.company if args.scope == "company" else MemoryScope.agent
        owner = None if scope == MemoryScope.company else ctx.agent_id
        existing = (await db.execute(select(Memory).where(Memory.scope == scope, Memory.agent_id.is_(owner) if owner is None
                                                          else Memory.agent_id == owner, Memory.key == args.key.strip()))).scalars().first()  # fmt: skip
        if existing:
            existing.content = args.content.strip()
            verb = "Updated"
        else:
            db.add(Memory(scope=scope, agent_id=owner, key=args.key.strip(), content=args.content.strip(), source="agent"))
            verb = "Saved"
        await db.commit()
    return f"{verb} {scope.value} note: {args.key}"


register(Tool(name="knowledge_search", description=(
    "Search Lets Automation's own documents (services, pricing, case studies, proposals, SOPs). Use it before "
    "quoting prices, results or client stories, and cite the sources."),
    input_model=SearchInput, side_effect="read", handler=_search, status=lambda a: f"Searched knowledge: {a.query}"))  # fmt: skip
register(Tool(name="memory_read", description="Read memory notes (your own and/or company-wide), optionally filtered by keyword.",
              input_model=MemoryReadInput, side_effect="read", handler=_memory_read, status=lambda a: "Read memory"))  # fmt: skip
register(Tool(name="memory_write", description=(
    "Save a short note to remember later (a fact, a client preference, a lesson). Same title updates the note."),
    input_model=MemoryWriteInput, side_effect="write", handler=_memory_write, status=lambda a: f"Noted: {a.key}"))  # fmt: skip
