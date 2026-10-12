"""Leads: list/filter, create/edit, CSV import (dedupe) and export."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Lead, LeadStatus, User
from app.services import leads as svc
from app.services import ratelimit

router = APIRouter(prefix="/api/leads", tags=["leads"])

MAX_CSV_BYTES = 2 * 1024 * 1024


class LeadIn(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    industry: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=300)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    source_url: str | None = Field(default=None, max_length=500)
    fit_score: int | None = Field(default=None, ge=1, le=10)
    fit_reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=5000)
    status: LeadStatus | None = None


class LeadPatch(BaseModel):
    company: str | None = Field(default=None, min_length=1, max_length=200)
    industry: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=300)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    fit_score: int | None = Field(default=None, ge=1, le=10)
    fit_reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=5000)
    status: LeadStatus | None = None


def _filtered(status: LeadStatus | None, q: str | None, industry: str | None, city: str | None, min_score: int | None) -> Any:
    query = select(Lead)
    if status is not None:
        query = query.where(Lead.status == status)
    if industry:
        query = query.where(func.lower(Lead.industry) == industry.lower())
    if city:
        query = query.where(func.lower(Lead.city) == city.lower())
    if min_score:
        query = query.where(Lead.fit_score >= min_score)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Lead.company.ilike(like), Lead.notes.ilike(like), Lead.website.ilike(like)))
    return query


@router.get("")
async def list_leads(status: LeadStatus | None = None, q: str | None = None, industry: str | None = None, city: str | None = None,
                     min_score: int | None = Query(default=None, ge=1, le=10), _user: User = Depends(current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:  # fmt: skip
    query = _filtered(status, q, industry, city, min_score).order_by(Lead.fit_score.desc().nulls_last(), Lead.id.desc()).limit(1000)
    leads = (await db.execute(query)).scalars().all()
    counts = dict((await db.execute(select(Lead.status, func.count()).group_by(Lead.status))).all())
    facets = {
        "industries": sorted({i for (i,) in (await db.execute(select(Lead.industry).distinct())).all() if i}),
        "cities": sorted({c for (c,) in (await db.execute(select(Lead.city).distinct())).all() if c}),
    }
    return {"leads": [svc.lead_out(lead) for lead in leads], "counts": {s.value: int(counts.get(s, 0)) for s in LeadStatus}, **facets}


@router.post("", status_code=201)
async def create_lead(body: LeadIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    res = await svc.upsert_leads(db, [body.model_dump(mode="json")], created_by=f"user:{user.id}", owner_user_id=user.id)
    await db.commit()
    if not res.created:
        raise HTTPException(409, f"Looks like a duplicate: {res.skipped[0] if res.skipped else 'already known'}.")
    lead = await db.get(Lead, res.created[0])
    assert lead is not None
    return svc.lead_out(lead)


@router.patch("/{lead_id}")
async def update_lead(lead_id: int, body: LeadPatch, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    lead = await db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "Lead not found.")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(lead, k, v.strip() if isinstance(v, str) else v)
    if changes.get("status") == LeadStatus.contacted:
        lead.last_contacted_at = utcnow()
    svc.refresh_keys(lead)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Another lead already has that website or phone.") from exc
    await db.refresh(lead)
    return svc.lead_out(lead)


@router.delete("/{lead_id}", status_code=204)
async def delete_lead(lead_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    lead = await db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "Lead not found.")
    await db.delete(lead)
    await db.commit()


@router.post("/import")
async def import_csv(file: UploadFile, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await ratelimit.enforce(f"lead-import:{user.id}", 10, 60, "Too many imports in a minute. Wait a moment and try again.")
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(400, "CSV is too large (max 2 MB).")
    rows, unknown = svc.parse_csv(svc.decode_csv(raw))
    if not rows:
        raise HTTPException(400, "No rows found. The first line must be headers, e.g. company,industry,city,website,phone,email.")
    if len(rows) > svc.MAX_CSV_ROWS:
        raise HTTPException(400, f"Too many rows ({len(rows)}); max {svc.MAX_CSV_ROWS} per import.")
    res = await svc.upsert_leads(db, rows, created_by=f"user:{user.id}", owner_user_id=user.id)
    await db.commit()
    return {"rows": len(rows), "created": len(res.created), "updated": len(res.updated), "skipped": res.skipped[:50], "unknown_columns": unknown}


@router.get("/export.csv")
async def export_csv(status: LeadStatus | None = None, q: str | None = None, industry: str | None = None, city: str | None = None,
                     min_score: int | None = None, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> Response:  # fmt: skip
    leads = (await db.execute(_filtered(status, q, industry, city, min_score).order_by(Lead.id))).scalars().all()
    stamp = utcnow().strftime("%Y%m%d")
    return Response(svc.to_csv(list(leads)), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="leads-{stamp}.csv"'})  # fmt: skip
