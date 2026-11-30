"""Settings → AI engine: pick the engine, connect a Claude / ChatGPT subscription from the browser, plan limits,
model per tier. Admin only."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import admin_user, current_user
from app.config import env_value, get_settings
from app.db import tenancy
from app.db.session import get_db
from app.models import Company, User
from app.services import engines
from app.services.engines import EngineError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/engines", tags=["engines"])

CliEngine = Literal["claude-cli", "codex-cli"]


async def _company(db: AsyncSession) -> Company:
    company = await tenancy.current_row(db)
    if company is None:
        raise HTTPException(503, "The company isn't set up yet.")
    return company


def _fail(exc: EngineError) -> HTTPException:
    return HTTPException(400, str(exc))


@router.get("")
async def overview(refresh: bool = Query(False), db: AsyncSession = Depends(get_db), _: User = Depends(admin_user)) -> dict[str, Any]:
    """Active engine + each engine's connection, account, plan limits, models and the model chosen per tier."""
    company = await _company(db)
    s = get_settings()
    client = not await tenancy.is_primary(db, company.id)
    if client:  # client companies run on their own API key only (never the founder's subscription)
        key_env = (company.settings_json or {}).get("anthropic_key_env")
        off = {"installed": False, "logged_in": False, "account": None, "models": [], "unavailable_models": [], "limits": None,
               "login": None, "tier_models": {}, "error": "Subscriptions are only for your own company."}  # fmt: skip
        return {"active": "api", "env_default": "api", "client": True, "key_env": key_env,
                "agent_models": {"chief": s.model_chief, "worker": s.model_worker, "cheap": s.model_cheap},
                "guard": engines.guard_settings(company),
                "engines": {"api": {"configured": bool(env_value(key_env)) if key_env else False}, "claude-cli": off, "codex-cli": off}}  # fmt: skip
    claude, codex = await asyncio.gather(engines.engine_status("claude-cli", refresh), engines.engine_status("codex-cli", refresh))
    key = s.anthropic_api_key
    chosen = (company.settings_json or {}).get("engine_models") or {}
    return {
        "active": engines.active_engine(company), "client": False, "key_env": None,
        "env_default": s.llm_backend.strip().lower(),
        "agent_models": {"chief": s.model_chief, "worker": s.model_worker, "cheap": s.model_cheap},
        "guard": engines.guard_settings(company),
        "engines": {
            "api": {"configured": bool(key) and key.startswith("sk-ant-api")},
            "claude-cli": claude | {"tier_models": chosen.get("claude-cli") or {}},
            "codex-cli": codex | {"tier_models": chosen.get("codex-cli") or {}},
        },
    }


class ActiveIn(BaseModel):
    engine: Literal["api", "claude-cli", "codex-cli"]


@router.put("/active")
async def set_active(body: ActiveIn, db: AsyncSession = Depends(get_db), _: User = Depends(admin_user)) -> dict[str, Any]:
    company = await _company(db)
    if body.engine in engines.CLI_ENGINES and not await tenancy.is_primary(db, company.id):
        raise HTTPException(400, "Client companies use their own API key; subscriptions are only for your own company.")
    if body.engine in engines.CLI_ENGINES:
        st = await engines.engine_status(body.engine, refresh=True)
        if not st.get("logged_in"):
            raise HTTPException(400, "Connect this subscription first, then switch to it.")
    company.settings_json = {**(company.settings_json or {}), "llm_backend": body.engine}
    flag_modified(company, "settings_json")
    await db.commit()
    log.info("AI engine switched to %s", body.engine)
    return {"active": body.engine}


class TierModelsIn(BaseModel):
    engine: CliEngine
    chief: str = Field(default="", max_length=120)
    worker: str = Field(default="", max_length=120)
    cheap: str = Field(default="", max_length=120)


@router.put("/models")
async def set_models(body: TierModelsIn, db: AsyncSession = Depends(get_db), _: User = Depends(admin_user)) -> dict[str, Any]:
    company = await _company(db)
    st = await engines.engine_status(body.engine)
    allowed = {m["id"] for m in st.get("models") or []}
    picks = {t: getattr(body, t).strip() for t in engines.TIERS}
    bad = [v for v in picks.values() if v and allowed and v not in allowed]
    if bad:
        raise HTTPException(400, f"Your plan doesn't offer: {', '.join(bad)}")
    settings = dict(company.settings_json or {})
    settings["engine_models"] = {**(settings.get("engine_models") or {}), body.engine: {k: v for k, v in picks.items() if v}}
    company.settings_json = settings
    flag_modified(company, "settings_json")
    await db.commit()
    return {"engine": body.engine, "tier_models": settings["engine_models"][body.engine]}


@router.post("/{engine}/login")
async def start_login(engine: CliEngine, _: User = Depends(admin_user)) -> dict[str, Any]:
    """Claude: returns the claude.ai sign-in link. ChatGPT: returns the device code + chatgpt.com link."""
    try:
        return await (engines.start_claude_login() if engine == "claude-cli" else engines.start_codex_login())
    except EngineError as exc:
        raise _fail(exc) from exc


@router.get("/{engine}/login")
async def login_status(engine: CliEngine, _: User = Depends(admin_user)) -> dict[str, Any]:
    return engines.login_state(engine) or {"engine": engine, "state": "none"}


class CodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=2000)


@router.post("/claude-cli/login/code")
async def claude_code(body: CodeIn, _: User = Depends(admin_user)) -> dict[str, Any]:
    """The one-time code claude.ai shows after sign-in; passed straight to the CLI (never stored or logged)."""
    try:
        return await engines.submit_claude_code(body.code)
    except EngineError as exc:
        raise _fail(exc) from exc


@router.post("/{engine}/login/cancel")
async def cancel(engine: CliEngine, _: User = Depends(admin_user)) -> dict[str, Any]:
    await engines.cancel_login(engine)
    return {"ok": True}


@router.post("/{engine}/logout")
async def logout(engine: CliEngine, db: AsyncSession = Depends(get_db), _: User = Depends(admin_user)) -> dict[str, Any]:
    company = await _company(db)
    try:
        await engines.logout(engine)
    except EngineError as exc:
        raise _fail(exc) from exc
    if engines.active_engine(company) == engine:  # don't leave agents on a disconnected engine
        company.settings_json = {**(company.settings_json or {}), "llm_backend": "api"}
        flag_modified(company, "settings_json")
        await db.commit()
    return {"ok": True, "active": engines.active_engine(company)}


@router.post("/claude-cli/limits/refresh")
async def refresh_limits(_: User = Depends(admin_user)) -> dict[str, Any]:
    """Claude reports limits only during a call: make one tiny call on the cheapest model."""
    from app.llm.cli_backend import CLIError

    try:
        await engines.refresh_claude_limits()
    except CLIError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"limits": engines.read_limits("claude-cli")}


@router.get("/guard")
async def guard_status(db: AsyncSession = Depends(get_db), _: User = Depends(current_user)) -> dict[str, Any]:
    """For the banner: is the active plan near/over its limit, are agents on a fallback, is scheduled work held?"""
    company = await _company(db)
    r = await engines.route(company)
    level = "limited" if r["limited"] else "fallback" if r["fallback"] else "hold" if r["hold"] else "warning" if r["warn"] else "ok"
    return {**r, "level": level, "active_name": engines.ENGINE_NAMES.get(r["active"]), "engine_name": engines.ENGINE_NAMES.get(r["engine"]),
            "resets_local": engines._local_time(r.get("resets_at")) if r.get("resets_at") else None}  # fmt: skip


class GuardIn(BaseModel):
    fallback: list[Literal["api", "claude-cli", "codex-cli"]] = Field(default_factory=list, max_length=2)
    warn_percent: int = Field(default=80, ge=10, le=100)
    hold_percent: int = Field(default=90, ge=10, le=100)
    switch_percent: int = Field(default=98, ge=10, le=100)


@router.put("/guard")
async def set_guard(body: GuardIn, db: AsyncSession = Depends(get_db), _: User = Depends(admin_user)) -> dict[str, Any]:
    if not body.warn_percent <= body.hold_percent <= 100 or not body.warn_percent <= body.switch_percent:
        raise HTTPException(400, "Warning must be at or below the pause and switch levels.")
    company = await _company(db)
    fallback = list(dict.fromkeys(e for e in body.fallback if e != engines.active_engine(company)))
    settings = dict(company.settings_json or {})
    settings["plan_guard"] = {**body.model_dump(), "fallback": fallback}
    company.settings_json = settings
    flag_modified(company, "settings_json")
    await db.commit()
    return engines.guard_settings(company)
