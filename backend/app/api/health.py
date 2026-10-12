"""Liveness/readiness: DB + Redis."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.redis import ping_redis

router = APIRouter(tags=["health"])


@router.get("/health")
@router.get("/api/health")
async def health(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    redis_ok = await ping_redis()
    ok = db_ok and redis_ok
    return JSONResponse({"status": "ok" if ok else "degraded", "db": db_ok, "redis": redis_ok}, status_code=200 if ok else 503)
