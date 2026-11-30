"""Liveness/readiness (`/health`) and the admin health dashboard (`/api/health/details`)."""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user
from app.config import get_settings
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Approval, ApprovalStatus, DocStatus, KnowledgeDoc, Run, RunStatus, User
from app.runtime import scheduler
from app.services.redis import get_redis, ping_redis

router = APIRouter(tags=["health"])

STARTED = time.monotonic()
WORKER_STALE_S = 180  # the scheduler ticks every minute
BACKUP_STALE_H = 30  # nightly backups


@router.get("/health")
@router.get("/api/health")
async def health(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    needs_redis = get_settings().run_mode == "worker"  # inline mode (dev) works without Redis
    redis_ok = await ping_redis() if needs_redis else None
    ok = db_ok and (redis_ok or not needs_redis)
    return JSONResponse({"status": "ok" if ok else "degraded", "db": db_ok, "redis": redis_ok}, status_code=200 if ok else 503)


async def _timed(coro: Any) -> tuple[bool, float]:
    start = time.perf_counter()
    try:
        await coro
        ok = True
    except Exception:  # noqa: BLE001
        ok = False
    return ok, round((time.perf_counter() - start) * 1000, 1)


def _age_s(iso: str | None) -> float | None:
    if not iso:
        return None
    then = datetime.fromisoformat(iso)
    return (datetime.now(timezone.utc) - then.astimezone(timezone.utc)).total_seconds()


def _read_files_dir(files_dir: str) -> tuple[Path, Any, str | None]:
    """(resolved FILES_DIR, its disk usage, the backup status file's text or None)."""
    root = Path(files_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    status_file = root / ".backup-status.json"
    try:
        raw = status_file.read_text(encoding="utf-8") if status_file.exists() else None
    except OSError:
        raw = "{"  # unreadable -> reported as such below
    return root, shutil.disk_usage(root), raw


@router.get("/api/health/details")
async def details(_admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Everything an admin needs to see the system is healthy (no secrets)."""
    s = get_settings()
    db_ok, db_ms = await _timed(db.execute(text("SELECT 1")))
    needs_redis = s.run_mode == "worker"
    redis_ok, redis_ms = await _timed(get_redis().ping()) if needs_redis else (False, 0.0)

    # Scheduler / worker liveness: the worker stamps Redis each minute; inline mode ticks in this process.
    stamp: str | None = None
    if s.run_mode == "worker":
        try:
            stamp = await get_redis().get("hq:scheduler:last_tick")
        except Exception:  # noqa: BLE001
            stamp = None
    if stamp is None and scheduler.last_tick is not None:
        stamp = scheduler.last_tick.isoformat()
    tick_age = _age_s(stamp)
    scheduler_ok = tick_age is not None and tick_age < WORKER_STALE_S

    _root, disk, backup_raw = await asyncio.to_thread(_read_files_dir, s.files_dir)  # filesystem work off the event loop
    free_gb = round(disk.free / 1e9, 1)

    backup: dict[str, Any] = {"ok": False, "last_at": None, "file": None, "note": "No backup recorded yet."}
    if backup_raw is not None:
        try:
            info = json.loads(backup_raw)
            age_s = _age_s(info.get("finished_at"))
            age_h = (1e9 if age_s is None else age_s) / 3600  # 0 s old is fresh, not missing
            backup = {"ok": info.get("ok", False) and age_h < BACKUP_STALE_H, "last_at": info.get("finished_at"),
                      "file": info.get("file"), "note": info.get("error") or ("" if age_h < BACKUP_STALE_H else "Last backup is old.")}  # fmt: skip
        except (ValueError, OSError):
            backup["note"] = "Backup status file unreadable."

    day_ago = utcnow() - timedelta(days=1)
    run_counts = dict((await db.execute(select(Run.status, func.count()).where(Run.status.in_((RunStatus.queued, RunStatus.running)))
                                       .group_by(Run.status))).all())  # fmt: skip
    failed_24h = (await db.execute(select(func.count()).select_from(Run).where(Run.status == RunStatus.failed, Run.created_at >= day_ago))).scalar_one()
    ok_24h = (await db.execute(select(func.count()).select_from(Run).where(Run.status == RunStatus.succeeded, Run.created_at >= day_ago))).scalar_one()
    pending = (await db.execute(select(func.count()).select_from(Approval).where(Approval.status == ApprovalStatus.pending))).scalar_one()
    docs_failed = (await db.execute(select(func.count()).select_from(KnowledgeDoc).where(KnowledgeDoc.status == DocStatus.failed))).scalar_one()

    checks = {
        "database": {"ok": db_ok, "ms": db_ms},
        "redis": {"ok": redis_ok, "ms": redis_ms, "needed": needs_redis},
        "scheduler": {"ok": scheduler_ok, "last_tick": stamp, "mode": s.run_mode, "enabled": s.run_mode == "worker" or s.scheduler_enabled},
        "disk": {"ok": free_gb > 2, "free_gb": free_gb, "total_gb": round(disk.total / 1e9, 1)},
        "backup": backup,
    }
    critical = db_ok and (redis_ok or not needs_redis) and (scheduler_ok or not checks["scheduler"]["enabled"])
    return {
        "status": "ok" if critical and all(c["ok"] for k, c in checks.items() if k in ("disk", "backup")) else ("degraded" if critical else "down"),
        "version": s.app_version,
        "uptime_s": int(time.monotonic() - STARTED),
        "checks": checks,
        "runs": {"queued": int(run_counts.get(RunStatus.queued, 0)), "running": int(run_counts.get(RunStatus.running, 0)),
                 "succeeded_24h": int(ok_24h), "failed_24h": int(failed_24h)},
        "approvals_pending": int(pending),
        "knowledge_failed": int(docs_failed),
    }
