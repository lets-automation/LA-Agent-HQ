"""Phase 8: rate limits (Redis-backed, memory fallback), security headers, health dashboard."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app import main
from app.api import chats
from app.config import get_settings
from app.models import User
from app.services import ratelimit
from app.services import redis as redis_svc
from tests.conftest import FakeRedis, login
from tests.test_chat import ORIGIN


async def test_security_headers(client: httpx.AsyncClient) -> None:
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


async def test_chat_rate_limit(client: httpx.AsyncClient, admin: User, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chats, "CHAT_PER_MIN", 2)
    await login(client, admin.email)
    conv = (await client.post("/api/conversations", json={}, headers=ORIGIN)).json()
    codes = [(await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": f"hi {i}"}, headers=ORIGIN)).status_code
             for i in range(3)]  # fmt: skip
    assert codes == [200, 200, 429]
    r = await client.post(f"/api/conversations/{conv['id']}/messages", json={"content": "again"}, headers=ORIGIN)
    assert "very fast" in r.json()["detail"] and r.headers["retry-after"] == "60"


async def test_global_api_limit_per_ip(client: httpx.AsyncClient, admin: User, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "API_REQUESTS_PER_MIN", 5)
    await login(client, admin.email)  # 1
    codes = [(await client.get("/api/auth/me")).status_code for _ in range(6)]
    assert codes[:4] == [200] * 4 and codes[-1] == 429
    assert (await client.get("/health")).status_code == 200  # health is not rate limited


async def test_worker_mode_shares_counters_in_redis_and_survives_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "run_mode", "worker")
    fake = FakeRedis()
    redis_svc.set_redis(fake)  # type: ignore[arg-type]
    assert [await ratelimit.hit("k", 2, 60) for _ in range(3)] == [False, False, True]
    assert any(k.startswith("hq:rl:k:") for k in fake.data)  # counted in Redis, shared by all API processes
    fake.up = False  # Redis outage: fall back to memory and stop calling Redis for a while
    assert [await ratelimit.hit("j", 2, 60) for _ in range(3)] == [False, False, True]
    fake.up = True
    await ratelimit.hit("i", 2, 60)
    assert not any(k.startswith("hq:rl:i:") for k in fake.data)


async def test_health_details_admin_only(client: httpx.AsyncClient, admin: User, staff: User) -> None:
    await login(client, staff.email)
    assert (await client.get("/api/health/details")).status_code == 403
    await client.post("/api/auth/logout", headers=ORIGIN)
    await login(client, admin.email)
    h = (await client.get("/api/health/details")).json()
    assert h["checks"]["database"]["ok"] and h["checks"]["redis"]["needed"] is False  # inline mode
    assert h["checks"]["backup"]["ok"] is False and "No backup" in h["checks"]["backup"]["note"]
    assert h["status"] == "degraded"  # no backup yet; scheduler is off in tests
    assert set(h["runs"]) == {"queued", "running", "succeeded_24h", "failed_24h"} and h["version"] == "dev"


async def test_health_reads_backup_status(client: httpx.AsyncClient, admin: User) -> None:
    status = Path(get_settings().files_dir) / ".backup-status.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    try:
        await login(client, admin.email)
        recent = datetime.now(timezone.utc).isoformat()
        status.write_text(json.dumps({"ok": True, "finished_at": recent, "file": "hq-20261012-0200.dump", "error": ""}))
        backup = (await client.get("/api/health/details")).json()["checks"]["backup"]
        assert backup["ok"] and backup["file"] == "hq-20261012-0200.dump"
        old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        status.write_text(json.dumps({"ok": True, "finished_at": old, "file": "hq-old.dump", "error": ""}))
        backup = (await client.get("/api/health/details")).json()["checks"]["backup"]
        assert not backup["ok"] and "old" in backup["note"]
    finally:
        status.unlink(missing_ok=True)
