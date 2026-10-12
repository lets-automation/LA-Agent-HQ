"""Lead tools: save/update public business leads (deduplicated) and query them."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.db.session import sessionmaker
from app.models import Lead, LeadStatus
from app.services.leads import upsert_leads
from app.tools.base import Tool, ToolContext, register

StatusName = Literal["new", "drafted", "contacted", "replied", "meeting", "proposal_sent", "won", "lost"]


class LeadItem(BaseModel):
    """Public business information only — never personal data about individuals."""

    company: str = Field(max_length=200)
    industry: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=300)
    phone: str | None = Field(default=None, max_length=40, description="Public business number, as published by the business")
    email: str | None = Field(default=None, max_length=254, description="Public business address (info@, sales@ …), not a person's")
    source_url: str | None = Field(default=None, max_length=500, description="Where you found it")
    fit_score: int | None = Field(default=None, ge=1, le=10)
    fit_reason: str | None = Field(default=None, max_length=500, description="One line: why this score")
    status: StatusName | None = None
    notes: str | None = Field(default=None, max_length=2000)


class UpsertInput(BaseModel):
    leads: list[LeadItem] = Field(min_length=1, max_length=50)


async def _upsert(ctx: ToolContext, args: UpsertInput) -> str:
    async with sessionmaker()() as db:
        res = await upsert_leads(db, [i.model_dump() for i in args.leads], created_by=f"agent:{ctx.agent_id}")
        await db.commit()
    parts = [f"{len(res.created)} new (ids {', '.join(map(str, res.created))})" if res.created else "0 new",
             f"{len(res.updated)} updated" if res.updated else ""]  # fmt: skip
    skipped = f"\nSkipped: {'; '.join(res.skipped[:20])}" if res.skipped else ""
    return "Leads saved: " + ", ".join(p for p in parts if p) + "." + skipped


class QueryInput(BaseModel):
    status: StatusName | None = None
    industry: str | None = None
    city: str | None = None
    min_score: int | None = Field(default=None, ge=1, le=10)
    search: str | None = Field(default=None, description="Matches company or notes")
    limit: int = Field(default=30, ge=1, le=100)


async def _query(_ctx: ToolContext, args: QueryInput) -> str:
    async with sessionmaker()() as db:
        q = select(Lead).order_by(Lead.fit_score.desc().nulls_last(), Lead.id.desc()).limit(args.limit)
        if args.status:
            q = q.where(Lead.status == LeadStatus(args.status))
        if args.industry:
            q = q.where(func.lower(Lead.industry).contains(args.industry.lower()))
        if args.city:
            q = q.where(func.lower(Lead.city).contains(args.city.lower()))
        if args.min_score:
            q = q.where(Lead.fit_score >= args.min_score)
        if args.search:
            like = f"%{args.search}%"
            q = q.where(or_(Lead.company.ilike(like), Lead.notes.ilike(like)))
        leads = (await db.execute(q)).scalars().all()
        total = (await db.execute(select(func.count()).select_from(Lead))).scalar_one()
    if not leads:
        return f"No matching leads ({total} leads in total)."
    rows = [f"#{lead.id} {lead.company} | {lead.industry or '-'} | {lead.city or '-'} | score {lead.fit_score or '-'} | "
            f"{lead.status.value} | {lead.phone or '-'} | {lead.email or '-'} | {lead.website or '-'}"
            + (f"\n    why: {lead.fit_reason}" if lead.fit_reason else "") for lead in leads]  # fmt: skip
    return f"{len(leads)} of {total} leads:\n" + "\n".join(rows)


register(Tool(name="leads_upsert", description=(
    "Save or update leads (deduplicated by website, phone, or company+city). Public business information only: "
    "company, industry, city, website, published business phone/email, source, fit score 1-10 and a reason. "
    "Never store personal data about individuals. To update a lead, send it again with the changed fields."),
    input_model=UpsertInput, side_effect="write", handler=_upsert, status=lambda a: f"Saved {len(a.leads)} lead(s)"))  # fmt: skip
register(Tool(name="leads_query", description="Find leads by status, industry, city, minimum fit score or text.",
              input_model=QueryInput, side_effect="read", handler=_query, status=lambda a: "Checked the leads list"))  # fmt: skip
