"""Company settings: name, mission, monthly budget, company-wide kill switch."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.config import get_settings
from app.db import tenancy
from app.db.session import get_db
from app.models import Company, User
from app.runtime import events
from app.services import engines

router = APIRouter(prefix="/api/company", tags=["company"])


class CompanyOut(BaseModel):
    name: str
    mission: str
    monthly_budget_usd: float
    paused: bool
    http_allowlist: list[str]


class CompanyPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    mission: str | None = Field(default=None, min_length=1, max_length=2000)
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=100_000)
    paused: bool | None = None
    http_allowlist: list[str] | None = Field(default=None, max_length=50)


async def _company(db: AsyncSession) -> Company:
    return await tenancy.current_row(db)


def _out(c: Company) -> CompanyOut:
    return CompanyOut(name=c.name, mission=c.mission, monthly_budget_usd=c.monthly_budget_usd, paused=c.paused,
                      http_allowlist=list((c.settings_json or {}).get("http_allowlist") or []))  # fmt: skip


def _domain(value: str) -> str:
    d = value.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    if not d or "." not in d or " " in d:
        raise HTTPException(400, f"{value!r} isn't a domain like api.example.com.")
    return d


@router.get("", response_model=CompanyOut)
async def get_company(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> CompanyOut:
    return _out(await _company(db))


@router.patch("", response_model=CompanyOut)
async def patch_company(body: CompanyPatch, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> CompanyOut:
    c = await _company(db)
    changes = body.model_dump(exclude_none=True)
    if "http_allowlist" in changes:
        allow = sorted({_domain(d) for d in changes.pop("http_allowlist")})
        c.settings_json = {**(c.settings_json or {}), "http_allowlist": allow}
    for field, value in changes.items():
        setattr(c, field, value.strip() if isinstance(value, str) else value)
    await db.commit()
    if "paused" in changes:
        await events.publish({"type": "company_paused" if c.paused else "company_resumed"})
    return _out(c)


@router.get("/system")
async def system(db: AsyncSession = Depends(get_db), _user: User = Depends(current_user)) -> dict[str, Any]:
    """Read-only facts from .env (limits, models, integrations) for the Settings page. No secrets."""
    s = get_settings()
    key = s.anthropic_api_key
    return {
        "models": {"chief": s.model_chief, "worker": s.model_worker, "cheap": s.model_cheap},
        "limits": {"max_agents": s.max_agents, "max_tool_steps": s.max_tool_steps, "max_hierarchy_depth": s.max_hierarchy_depth,
                   "max_run_minutes": s.max_run_minutes, "max_runs_per_hour": s.max_runs_per_hour, "max_users": s.max_users},
        "auto_approve_hires": s.auto_approve_hires,
        "run_mode": s.run_mode,
        "llm_backend": engines.active_engine(await tenancy.current_row(db)),
        "timezone": s.timezone,
        "integrations": {"anthropic_api_key": bool(key) and not key.startswith("sk-ant-REPLACE"),
                         "whatsapp": bool(s.whatsapp_webhook_url), "email_smtp": bool(s.smtp_host and s.smtp_from),
                         "linkedin_webhook": bool(s.linkedin_webhook_url), "claude_code_routine": bool(s.routine_fire_url and s.routine_fire_token)},
    }  # fmt: skip
