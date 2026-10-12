"""FastAPI entry point: `uvicorn app.main:app --reload` (from backend/)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

import app.tools.all  # noqa: F401  (populate the tool registry)
from app.api import activity, agents, approvals, auth, budget, chats, company, files, health, hires, knowledge, leads, tasks, users
from app.config import get_settings
from app.db.session import sessionmaker
from app.runtime import events, scheduler
from app.services.seed import ensure_company, seed_agents

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


async def first_run_setup() -> None:
    """Company row + starter agents (no-ops after the first start)."""
    async with sessionmaker()() as db:
        await ensure_company(db)
        await seed_agents(db)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    s = get_settings()
    s.require_secrets()
    try:
        await first_run_setup()
    except Exception:  # noqa: BLE001 — DB may not be migrated yet; /health will say so
        log.exception("First-run setup failed (did you run `alembic upgrade head`?)")
    background: list[asyncio.Task[None]] = []
    if s.run_mode == "worker":
        background.append(asyncio.create_task(events.relay_from_redis()))  # live activity from the worker
    elif s.scheduler_enabled:
        background.append(asyncio.create_task(scheduler.run_forever()))  # heartbeats in-process
    yield
    for task in background:
        task.cancel()


def create_app() -> FastAPI:
    app = FastAPI(title="LA Agent HQ", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)

    @app.middleware("http")
    async def origin_check(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """CSRF defence: state-changing requests from a browser must come from our own origin."""
        origin = request.headers.get("origin")
        if request.method in UNSAFE_METHODS and origin and origin.rstrip("/") not in get_settings().origins:
            return JSONResponse({"detail": "Request blocked: unknown origin."}, status_code=403)
        return await call_next(request)

    app.include_router(health.router)
    for module in (auth, chats, files, budget, company, agents, hires, approvals, tasks, activity, users, knowledge, leads):
        app.include_router(module.router)
    return app


app = create_app()
