"""Test fixtures: per-test SQLite file (async), fake Redis, HTTP client. No real network or API calls."""

from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

os.environ["SESSION_SECRET"] = "test-secret-" + "x" * 40
os.environ["ANTHROPIC_API_KEY"] = "test-key"
os.environ["ALLOWED_ORIGINS"] = "http://testserver,http://localhost:3000"
os.environ["FILES_DIR"] = tempfile.mkdtemp(prefix="hq-test-files-")
os.environ["SCHEDULER_ENABLED"] = "false"  # tests call scheduler.tick() explicitly
os.environ["EMBEDDINGS"] = "hash"  # no model download in tests
os.environ["LLM_BACKEND"] = "api"  # tests always use the scripted fake client, never a real CLI
os.environ["QUALITY_AUTO_DELAY_S"] = "0"  # quality re-checks run right after a setup change (tests wait_idle)

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from app.db import session as db_session  # noqa: E402
from app.db import tenancy
from app.db.base import Base  # noqa: E402
from app.llm import gateway  # noqa: E402
from app.models import Role, User  # noqa: E402
from app.runtime import queue  # noqa: E402
from app.services import ratelimit  # noqa: E402
from app.services import redis as redis_svc  # noqa: E402
from app.services.auth import hash_password  # noqa: E402
from app.services.seed import ensure_company, seed_agents  # noqa: E402
from tests.fakes import FakeAnthropic  # noqa: E402

PASSWORD = "correct-horse-battery"


class FakeRedis:
    """Just enough Redis for health checks, rate limits and heartbeat stamps."""

    def __init__(self, up: bool = True) -> None:
        self.up = up
        self.data: dict[str, str] = {}

    def _check(self) -> None:
        if not self.up:
            raise ConnectionError("down")

    async def ping(self) -> bool:
        self._check()
        return True

    async def incr(self, key: str) -> int:
        self._check()
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    async def expire(self, key: str, seconds: int) -> bool:
        self._check()
        return key in self.data

    async def set(self, key: str, value: str, **_kw: object) -> bool:
        self._check()
        self.data[key] = str(value)
        return True

    async def get(self, key: str) -> str | None:
        self._check()
        return self.data.get(key)


@pytest.fixture(autouse=True)
async def engine(tmp_path: Path) -> AsyncIterator[object]:
    # A file DB (not :memory:) so concurrent agent runs get their own connections, like Postgres in production.
    eng = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}", connect_args={"timeout": 30})
    db_session.set_engine(eng)  # first: it turns on foreign keys for every pooled connection, including this one
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    redis_svc.set_redis(FakeRedis())  # type: ignore[arg-type]
    ratelimit.reset_local()
    tenancy.remember_primary(None)  # fresh DB: the primary company is found/created again
    tenancy.current_company.set(None)
    yield eng
    await queue.wait_idle()  # background agent runs finish before the DB goes away
    queue._drains.clear()
    await eng.dispose()
    redis_svc.set_redis(None)


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """No network in tests: made-up host names resolve to a public address, unless a test maps them elsewhere."""
    from app.services import netguard

    table: dict[str, list[str]] = {}

    async def resolve(host: str) -> list[str]:
        return table.get(host, ["93.184.216.34"])

    monkeypatch.setattr(netguard, "resolve", resolve)
    return table


@pytest.fixture(autouse=True)
def mcp_auth_probe(monkeypatch: pytest.MonkeyPatch) -> Any:
    """No network in tests: connected apps publish no sign-in requirements unless a test uses the real probe
    (this fixture's return value) with a fake HTTP transport."""
    from app.services import mcp as mcp_svc

    real = mcp_svc.discover_auth

    async def none(server: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(mcp_svc, "discover_auth", none)
    return real


@pytest.fixture(autouse=True)
def llm() -> FakeAnthropic:
    """Every test gets a scripted fake Claude client (never the real API)."""
    fake = FakeAnthropic()
    gateway.set_client(fake)
    (Path(os.environ["FILES_DIR"]) / ".engine-limits.json").unlink(missing_ok=True)  # plan-limit snapshots are per test
    return fake


@pytest.fixture()
async def company(db: AsyncSession) -> None:
    """Company row + starter agents from config/company_template.yaml."""
    c = await ensure_company(db)
    with tenancy.use_company(c.id):
        await seed_agents(db)


@pytest.fixture()
async def db() -> AsyncIterator[AsyncSession]:
    async with db_session.sessionmaker()() as s:
        yield s


async def _make_user(db: AsyncSession, email: str, role: Role) -> User:
    u = User(name=email.split("@")[0].title(), email=email, role=role, password_hash=hash_password(PASSWORD))
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


@pytest.fixture()
async def admin(db: AsyncSession) -> User:
    return await _make_user(db, "founder@example.com", Role.admin)


@pytest.fixture()
async def staff(db: AsyncSession) -> User:
    return await _make_user(db, "sales@example.com", Role.staff)


@pytest.fixture()
async def client() -> AsyncIterator[httpx.AsyncClient]:
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            yield c


async def login(c: httpx.AsyncClient, email: str) -> httpx.Response:
    return await c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
