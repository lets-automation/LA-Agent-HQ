"""FastAPI entry point: `uvicorn app.main:app --reload` (from backend/)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

import app.tools.all  # noqa: F401  (populate the tool registry)
from app.api import (
    activity,
    agents,
    alerts,
    approvals,
    attention,
    auth,
    budget,
    channels,
    chats,
    companies,
    company,
    engines,
    files,
    health,
    hires,
    integrations,
    knowledge,
    leads,
    mcp,
    missions,
    projects,
    quality,
    research,
    routines,
    skills,
    tasks,
    telegram,
    today,
    users,
    watchers,
)
from app.config import get_settings
from app.db import tenancy
from app.db.session import sessionmaker
from app.logs import setup_logging
from app.runtime import events, scheduler
from app.services import ratelimit
from app.services.seed import ensure_company, seed_agents

setup_logging(get_settings().log_level)
log = logging.getLogger(__name__)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
API_REQUESTS_PER_MIN = 600  # per IP, all /api routes together (generous: the UI polls)


async def first_run_setup() -> None:
    """Company row + starter agents (no-ops after the first start)."""
    async with sessionmaker()() as db:
        company = await ensure_company(db)
        with tenancy.use_company(company.id):
            await seed_agents(db)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    s = get_settings()
    s.require_secrets()
    from app import hardening, obs

    hardening.make_non_dumpable()  # CLI child processes can't read this process's secrets (/proc/<pid>/environ)

    obs.setup()
    try:
        await first_run_setup()
    except Exception:  # noqa: BLE001 — DB may not be migrated yet; /health will say so
        log.exception("First-run setup failed (did you run `alembic upgrade head`?)")
    try:  # replies/runs this process was doing when it stopped can't finish any more: close them properly
        from app.runtime import recovery

        await recovery.recover_interrupted(chat=True, background=s.run_mode == "inline")
    except Exception:  # noqa: BLE001 — never block startup
        log.exception("Recovering interrupted work failed")
    background: list[asyncio.Task[None]] = []
    if s.run_mode == "worker":
        background.append(asyncio.create_task(events.relay_from_redis()))  # live activity from the worker
    elif s.scheduler_enabled:
        background.append(asyncio.create_task(scheduler.run_forever()))  # heartbeats in-process
    if s.telegram_bot_token:  # Board bot: long polling + event notifications (API process only)
        from app.services import telegram as telegram_svc

        background.append(asyncio.create_task(telegram_svc.run_forever()))
        background.append(asyncio.create_task(telegram_svc.notify_forever()))
    if s.app_env != "test":
        from app.services import channels as channels_svc

        background += [asyncio.create_task(job) for job in channels_svc.background_tasks()]  # Slack / Discord / WhatsApp Board
    yield
    for task in background:
        task.cancel()


def create_app() -> FastAPI:
    # Interactive API docs only outside production (the schema maps every endpoint for an attacker).
    docs = not get_settings().is_production
    app = FastAPI(title="LA Agent HQ", lifespan=lifespan, docs_url="/api/docs" if docs else None,
                  openapi_url="/api/openapi.json" if docs else None, redoc_url=None)  # fmt: skip

    @app.middleware("http")
    async def origin_check(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """CSRF defence (foreign Origin on unsafe methods -> 403), a per-IP API rate limit, security headers."""
        origin = request.headers.get("origin")
        if request.method in UNSAFE_METHODS and origin and origin.rstrip("/") not in get_settings().origins:
            return JSONResponse({"detail": "Request blocked: unknown origin."}, status_code=403)
        if request.url.path.startswith("/api/") and await ratelimit.hit(f"api:{ratelimit.client_ip(request)}", API_REQUESTS_PER_MIN, 60):
            return JSONResponse({"detail": "Too many requests. Slow down for a minute."}, status_code=429, headers={"Retry-After": "60"})
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if get_settings().is_production:  # API answers are data, never a page: nothing may run in them
            response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response

    app.include_router(health.router)
    for module in (auth, chats, files, budget, company, agents, hires, approvals, tasks, activity, users, knowledge, leads, engines, alerts,
                   integrations, routines, telegram, mcp, skills, quality, companies, missions, attention, watchers, research, channels, projects, today):
        app.include_router(module.router)
    return app


app = create_app()
