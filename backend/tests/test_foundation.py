"""Phase 0: health, auth (login/logout/me), roles, sessions, CSRF origin check, user script logic."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user
from app.config import get_settings
from app.db.base import utcnow
from app.models import Company, Role, User, UserSession
from app.services import redis as redis_svc
from app.services.auth import add_user, hash_password, verify_password
from tests.conftest import PASSWORD, FakeRedis, login


async def test_health_ok(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "run_mode", "worker")  # production: Redis is required
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": True, "redis": True}


async def test_health_reports_redis_down(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "run_mode", "worker")
    redis_svc.set_redis(FakeRedis(up=False))  # type: ignore[arg-type]
    r = await client.get("/api/health")
    assert r.status_code == 503 and r.json()["redis"] is False


async def test_health_inline_mode_needs_no_redis(client: httpx.AsyncClient) -> None:
    redis_svc.set_redis(FakeRedis(up=False))  # type: ignore[arg-type]
    r = await client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "db": True, "redis": None}


async def test_company_created_on_startup(client: httpx.AsyncClient, db: AsyncSession) -> None:
    company = (await db.execute(select(Company))).scalar_one()
    assert company.name == "Lets Automation" and "Gujarat" in company.mission


def test_password_hashing_long_passwords() -> None:
    long_pw = "x" * 100
    h = hash_password(long_pw)
    assert verify_password(long_pw, h)
    assert not verify_password("x" * 99, h)  # >72 bytes isn't silently truncated
    assert not verify_password("anything", "garbage")


async def test_me_requires_login(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/auth/me")
    assert r.status_code == 401 and r.json()["detail"] == "Please log in."


async def test_login_me_logout(client: httpx.AsyncClient, admin: User) -> None:
    r = await login(client, "FOUNDER@example.com")
    assert r.status_code == 200 and r.json()["role"] == "admin"
    cookie = r.headers["set-cookie"]
    assert "hq_session=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    me = await client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["email"] == "founder@example.com"
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_wrong_password_and_inactive(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    r = await client.post("/api/auth/login", json={"email": admin.email, "password": "nope-nope-nope"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong email or password."
    admin.active = False
    await db.commit()
    assert (await login(client, admin.email)).status_code == 401


async def test_session_revoked_when_user_deactivated(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    admin.active = False
    await db.commit()
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_expired_session_rejected(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    await login(client, admin.email)
    for s in (await db.execute(select(UserSession))).scalars():
        s.expires_at = utcnow() - timedelta(minutes=1)
    await db.commit()
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_session_token_not_stored_in_plaintext(client: httpx.AsyncClient, admin: User, db: AsyncSession) -> None:
    r = await login(client, admin.email)
    token = r.cookies.get("hq_session") or client.cookies.get("hq_session")
    row = (await db.execute(select(UserSession))).scalar_one()
    assert token and row.token_hash != token and len(row.token_hash) == 64


async def test_login_rate_limited(client: httpx.AsyncClient, admin: User) -> None:
    codes = [(await client.post("/api/auth/login", json={"email": admin.email, "password": "bad-password"})).status_code for _ in range(11)]
    assert codes[-1] == 429


async def test_cross_origin_post_blocked(client: httpx.AsyncClient, admin: User) -> None:
    r = await client.post("/api/auth/login", json={"email": admin.email, "password": PASSWORD},
                          headers={"Origin": "https://evil.example"})  # fmt: skip
    assert r.status_code == 403
    ok = await client.post("/api/auth/login", json={"email": admin.email, "password": PASSWORD},
                           headers={"Origin": "http://localhost:3000"})  # fmt: skip
    assert ok.status_code == 200


async def test_admin_role_guard(client: httpx.AsyncClient, admin: User, staff: User) -> None:
    from app.main import create_app

    app = create_app()

    @app.get("/api/_admin_only")
    async def _admin_only(u: User = Depends(admin_user)) -> dict[str, str]:
        return {"ok": u.email}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        await login(c, staff.email)
        assert (await c.get("/api/_admin_only")).status_code == 403
        await login(c, admin.email)
        assert (await c.get("/api/_admin_only")).status_code == 200


async def test_add_user_rules(db: AsyncSession, admin: User) -> None:
    with pytest.raises(ValueError, match="at least"):
        await add_user(db, "Short", "s@example.com", "short")
    with pytest.raises(ValueError, match="already exists"):
        await add_user(db, "Dup", "Founder@Example.com", PASSWORD)
    for i in range(3):
        await add_user(db, f"S{i}", f"s{i}@example.com", PASSWORD)
    with pytest.raises(ValueError, match="MAX_USERS"):
        await add_user(db, "Fifth", "five@example.com", PASSWORD, Role.staff)
