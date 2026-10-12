"""FastAPI entry point: `uvicorn app.main:app --reload` (from backend/)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api import auth, health
from app.config import get_settings
from app.db.session import sessionmaker
from app.models import DEFAULT_MISSION, Company

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


async def ensure_company() -> None:
    """Create the single Company row on first start."""
    s = get_settings()
    async with sessionmaker()() as db:
        if (await db.execute(select(Company.id))).first() is None:
            db.add(Company(name=s.company_name, mission=DEFAULT_MISSION, monthly_budget_usd=s.monthly_budget_usd, settings_json={}))
            await db.commit()
            log.info("Created company %r", s.company_name)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    get_settings().require_secrets()
    try:
        await ensure_company()
    except Exception:  # noqa: BLE001 — DB may not be migrated yet; /health will say so
        log.exception("Could not ensure company row (did you run `alembic upgrade head`?)")
    yield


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
    app.include_router(auth.router)
    return app


app = create_app()
