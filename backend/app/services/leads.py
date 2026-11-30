"""Leads: normalisation, dedupe-aware upsert, CSV import/export (logic ported from la-agent-office)."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Lead, LeadStatus

FIELDS = ("company", "industry", "city", "website", "phone", "email", "source_url", "fit_score", "fit_reason", "notes")
EXPORT_COLUMNS = ["id", "company", "industry", "city", "website", "phone", "email", "fit_score", "fit_reason", "status",
                  "notes", "source_url", "created_by", "created_at", "last_contacted_at"]  # fmt: skip
HEADER_ALIASES = {
    "company": "company", "company name": "company", "business": "company", "name": "company",
    "industry": "industry", "sector": "industry", "category": "industry",
    "city": "city", "location": "city", "town": "city",
    "website": "website", "url": "website", "site": "website", "web": "website",
    "phone": "phone", "mobile": "phone", "phone number": "phone", "contact": "phone", "whatsapp": "phone",
    "email": "email", "e-mail": "email", "mail": "email",
    "source": "source_url", "source url": "source_url",
    "fit": "fit_score", "fit score": "fit_score", "score": "fit_score",
    "reason": "fit_reason", "fit reason": "fit_reason",
    "status": "status", "stage": "status", "notes": "notes", "note": "notes",
}  # fmt: skip
MAX_CSV_ROWS = 2000


def normalize_website(url: str | None) -> str | None:
    """'https://www.Foo.com/x' -> 'foo.com'."""
    if not url:
        return None
    host = re.sub(r"^[a-z]+://", "", url.strip().lower())
    host = host.split("/", 1)[0].split("?", 1)[0].removeprefix("www.")
    return host or None


def normalize_phone(phone: str | None) -> str | None:
    """Digits only; Indian country code / leading 0 stripped to the last 10 digits."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) > 10:
        digits = digits[-10:]
    return digits or None


def name_key(company: str, city: str | None) -> str:
    def norm(s: str) -> str:
        s = re.sub(r"\b(pvt|private|ltd|limited|llp|inc|co|company|the)\b", " ", s.lower())
        return re.sub(r"[^a-z0-9]+", "", s)

    return f"{norm(company)}|{norm(city or '')}"


def refresh_keys(lead: Lead) -> None:
    lead.website_key = normalize_website(lead.website)
    lead.phone_key = normalize_phone(lead.phone)
    lead.name_key = name_key(lead.company, lead.city)


@dataclass
class UpsertResult:
    created: list[int] = field(default_factory=list)
    updated: list[int] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # reasons


def _clean(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in FIELDS:
        v = item.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        out[k] = v.strip() if isinstance(v, str) else v
    if "fit_score" in out:
        try:
            out["fit_score"] = max(1, min(10, int(float(out["fit_score"]))))
        except (TypeError, ValueError):
            out.pop("fit_score")
    return out


async def find_duplicate(db: AsyncSession, data: dict[str, Any]) -> Lead | None:
    conds = []
    if wk := normalize_website(data.get("website")):
        conds.append(Lead.website_key == wk)
    if pk := normalize_phone(data.get("phone")):
        conds.append(Lead.phone_key == pk)
    conds.append(Lead.name_key == name_key(data["company"], data.get("city")))
    return (await db.execute(select(Lead).where(or_(*conds)).limit(1))).scalars().first()


async def upsert_leads(db: AsyncSession, items: list[dict[str, Any]], *, created_by: str, overwrite: bool = False,
                       owner_user_id: int | None = None) -> UpsertResult:  # fmt: skip
    """Create new leads; for duplicates fill empty fields (or overwrite when `overwrite`). Caller commits."""
    res = UpsertResult()
    for raw in items:
        data = _clean(raw)
        if not data.get("company"):
            res.skipped.append("missing company name")
            continue
        status = raw.get("status") if raw.get("status") in LeadStatus._value2member_map_ else None
        try:
            async with db.begin_nested():  # one bad row (key collision) must not undo the others
                existing = await find_duplicate(db, data)
                if existing is None:
                    lead = Lead(**data, created_by=created_by, owner_user_id=owner_user_id, status=LeadStatus(status or "new"))
                    refresh_keys(lead)
                    db.add(lead)
                    await db.flush()
                    res.created.append(lead.id)
                    continue
                changed = False
                for k, v in data.items():
                    current = getattr(existing, k)
                    if k == "notes" and current and v not in current:
                        existing.notes, changed = f"{current}\n{v}", True
                    elif (overwrite or current in (None, "")) and current != v:
                        setattr(existing, k, v)
                        changed = True
                if status and existing.status.value != status:
                    existing.status, changed = LeadStatus(status), True
                refresh_keys(existing)
                await db.flush()
        except IntegrityError:
            res.skipped.append(f"{data['company']}: its website/phone belongs to another lead")
            continue
        if changed:
            res.updated.append(existing.id)
        else:
            res.skipped.append(f"{data['company']}: already known (lead #{existing.id})")
    return res


def decode_csv(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_csv(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Map CSV rows to lead dicts via HEADER_ALIASES. Returns (rows, unknown_headers)."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], []
    mapping = {h: HEADER_ALIASES.get(h.strip().lower().replace("_", " "), HEADER_ALIASES.get(h.strip().lower()))
               for h in reader.fieldnames if h}  # fmt: skip
    unknown = [h for h, v in mapping.items() if v is None]
    rows = []
    for raw in reader:
        row = {f: (raw.get(h) or "").strip() for h, f in mapping.items() if f and (raw.get(h) or "").strip()}
        if row:
            rows.append(row)
    return rows, unknown


def to_csv(leads: list[Lead]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS)
    w.writeheader()
    for lead in leads:
        row = {k: getattr(lead, k, None) for k in EXPORT_COLUMNS}
        row["status"] = lead.status.value
        for k in ("created_at", "last_contacted_at"):
            row[k] = row[k].isoformat(timespec="minutes") if row[k] else ""
        w.writerow(row)
    return buf.getvalue()


def lead_out(lead: Lead) -> dict[str, Any]:
    out = {k: getattr(lead, k) for k in ("id", *FIELDS, "created_by", "owner_user_id")}
    out["status"] = lead.status.value
    out["created_at"] = lead.created_at.isoformat() if lead.created_at else None
    out["updated_at"] = lead.updated_at.isoformat() if lead.updated_at else None
    out["last_contacted_at"] = lead.last_contacted_at.isoformat() if lead.last_contacted_at else None
    out["last_inbound_at"] = lead.last_inbound_at.isoformat() if lead.last_inbound_at else None
    out["followup_step"] = lead.followup_step or 0
    out["next_followup_at"] = lead.next_followup_at.isoformat() if lead.next_followup_at else None
    return out
