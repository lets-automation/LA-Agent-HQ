"""Companies (Phase 9): several AI offices in one deployment, each with isolated data and its own API key.

The first company is the founder's own (primary): the only one that may use the Claude/ChatGPT subscription
engines. Every other company runs on its own Anthropic API key (`.env` variable named per company), never on the
founder's key or subscription. Internal users switch between companies (cookie `hq_company`).
"""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import COMPANY_COOKIE, admin_user, current_user
from app.config import env_value, get_settings
from app.db import tenancy
from app.db.session import get_db
from app.models import Agent, AgentStatus, Company, User
from app.services import templates

router = APIRouter(prefix="/api/companies", tags=["companies"])


async def _out(db: AsyncSession, companies: list[Company]) -> list[dict[str, Any]]:
    primary = await tenancy.primary_id(db)
    current = await tenancy.current_id(db)
    counts = dict((await db.execute(select(Agent.company_id, func.count()).where(Agent.status != AgentStatus.terminated)
                                    .group_by(Agent.company_id).execution_options(all_companies=True))).all())  # fmt: skip
    out = []
    for c in companies:
        key_env = (c.settings_json or {}).get("anthropic_key_env")
        out.append({"id": c.id, "name": c.name, "mission": c.mission, "primary": c.id == primary, "current": c.id == current,
                    "paused": c.paused, "agents": counts.get(c.id, 0), "key_env": key_env,
                    "key_set": bool(env_value(key_env)) if key_env else c.id == primary})  # fmt: skip
    return out


@router.get("")
async def list_companies(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return await _out(db, list((await db.execute(select(Company).order_by(Company.id))).scalars()))


class CompanyIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    mission: str = Field(default="", max_length=2000)
    key_env: str = Field(min_length=3, max_length=81)
    start: Literal["starter", "blank", "template"] = "starter"
    template: dict[str, Any] | None = None
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=100_000)


@router.post("", status_code=201)
async def create(body: CompanyIn, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await tenancy.primary_id(db)
    try:
        company, warnings = await templates.create_company(db, name=body.name, mission=body.mission, key_env=body.key_env.strip(),
                                                           start=body.start, template=body.template, monthly_budget_usd=body.monthly_budget_usd)  # fmt: skip
    except templates.TemplateError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"company": (await _out(db, [company]))[0], "warnings": warnings}


class CompanyPatch(BaseModel):
    key_env: str | None = Field(default=None, max_length=81)


@router.patch("/{company_id}")
async def update(company_id: int, body: CompanyPatch, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    company = await db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "Company not found.")
    if body.key_env is not None:
        if await tenancy.is_primary(db, company.id):
            raise HTTPException(400, "Your own company uses ANTHROPIC_API_KEY (or your subscription), set in .env.")
        if not templates.KEY_ENV_RE.match(body.key_env.strip()):
            raise HTTPException(400, "Use a .env variable name like ACME_ANTHROPIC_API_KEY.")
        company.settings_json = {**(company.settings_json or {}), "anthropic_key_env": body.key_env.strip()}
        flag_modified(company, "settings_json")
    await db.commit()
    return (await _out(db, [company]))[0]


class SwitchIn(BaseModel):
    company_id: int


@router.post("/switch")
async def switch(body: SwitchIn, response: Response, _: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    company = await db.get(Company, body.company_id)
    if company is None:
        raise HTTPException(404, "Company not found.")
    response.set_cookie(COMPANY_COOKIE, str(company.id), httponly=True, samesite="lax", secure=get_settings().is_production,
                        max_age=60 * 60 * 24 * 365, path="/")  # fmt: skip
    tenancy.set_company(company.id)
    return (await _out(db, [company]))[0]


@router.get("/{company_id}/export")
async def export(company_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> Response:
    """The company's team setup as a template file (no data, no secrets)."""
    company = await db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "Company not found.")
    with tenancy.use_company(company.id):
        data = await templates.export_company(db, company)
    safe = "".join(ch if ch.isalnum() else "-" for ch in company.name).strip("-").lower() or "company"
    return Response(json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-template.json"'})  # fmt: skip


class DeleteIn(BaseModel):
    confirm_name: str


@router.post("/{company_id}/delete")
async def remove(company_id: int, body: DeleteIn, response: Response, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Delete a client company and ALL its data (agents, chats, tasks, leads, knowledge…). Can't be undone."""
    company = await db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "Company not found.")
    if await tenancy.is_primary(db, company.id):
        raise HTTPException(400, "Your own company can't be deleted.")
    if body.confirm_name.strip() != company.name:
        raise HTTPException(400, "Type the company's exact name to confirm.")
    await db.execute(delete(Company).where(Company.id == company.id))  # the database cascades to all its rows
    await db.commit()
    response.delete_cookie(COMPANY_COOKIE, path="/")
    return {"ok": True}
