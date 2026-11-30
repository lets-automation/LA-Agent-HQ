"""Settings → AI engine: switching engines, per-tier models, browser sign-in (Codex device code), plan limits."""

from __future__ import annotations

import asyncio
import json
from typing import Any, ClassVar

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.llm import cli_backend, gateway
from app.models import Company, User
from app.services import engines
from tests.conftest import login

ORIGIN = {"Origin": "http://testserver"}


def _status(logged_in: bool, models: list[str]) -> dict[str, Any]:
    return {"installed": True, "logged_in": logged_in, "account": {"email": "me@example.com", "plan": "pro"} if logged_in else None,
            "models": [{"id": m, "name": m, "description": ""} for m in models], "unavailable_models": [], "limits": None}  # fmt: skip


@pytest.fixture(autouse=True)
def clear_engine_state() -> Any:
    engines._status_cache.clear()
    engines._models_cache.clear()
    engines._logins.clear()
    yield
    engines._logins.clear()


@pytest.fixture()
def fake_status(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    state = {"claude-cli": _status(True, ["sonnet", "haiku", "claude-opus-5-5"]), "codex-cli": _status(False, [])}

    async def claude(refresh: bool = False) -> dict[str, Any]:
        return dict(state["claude-cli"])

    async def codex(refresh: bool = False) -> dict[str, Any]:
        return dict(state["codex-cli"])

    monkeypatch.setattr(engines, "claude_status", claude)
    monkeypatch.setattr(engines, "codex_status", codex)
    return state


def test_engine_model_mapping() -> None:
    company = Company(name="x", mission="", settings_json={"engine_models": {"claude-cli": {"chief": "sonnet"}}})
    assert engines.engine_model("claude-cli", "claude-opus-5-5", company) == "sonnet"  # tier override (plan without Opus)
    assert engines.engine_model("claude-cli", "claude-haiku-5-5", company) == "claude-haiku-5-5"
    assert engines.engine_model("codex-cli", "claude-sonnet-5-5", company) == ""  # Codex default
    assert engines.engine_model("codex-cli", "gpt-x", company) == "gpt-x"
    assert engines.active_engine(Company(name="x", mission="", settings_json={"llm_backend": "codex-cli"})) == "codex-cli"
    assert engines.active_engine(Company(name="x", mission="", settings_json={})) == "api"  # tests pin LLM_BACKEND=api


async def test_overview_switch_and_models(client: httpx.AsyncClient, admin: User, staff: User, db: Any,
                                          fake_status: dict[str, dict[str, Any]]) -> None:  # fmt: skip
    await login(client, staff.email)
    assert (await client.get("/api/engines")).status_code == 403  # admin only
    await login(client, admin.email)
    data = (await client.get("/api/engines")).json()
    assert data["active"] == "api" and data["engines"]["claude-cli"]["account"]["plan"] == "pro"

    r = await client.put("/api/engines/active", json={"engine": "codex-cli"}, headers=ORIGIN)
    assert r.status_code == 400 and "Connect" in r.json()["detail"]
    assert (await client.put("/api/engines/active", json={"engine": "claude-cli"}, headers=ORIGIN)).status_code == 200
    assert (await client.get("/api/company/system")).json()["llm_backend"] == "claude-cli"

    r = await client.put("/api/engines/models", json={"engine": "claude-cli", "chief": "gpt-nope"}, headers=ORIGIN)
    assert r.status_code == 400
    r = await client.put("/api/engines/models", json={"engine": "claude-cli", "chief": "sonnet", "cheap": "haiku"}, headers=ORIGIN)
    assert r.json()["tier_models"] == {"chief": "sonnet", "cheap": "haiku"}
    company = (await db.execute(select(Company))).scalars().one()
    await db.refresh(company)
    assert company.settings_json["llm_backend"] == "claude-cli"
    assert engines.engine_model("claude-cli", "claude-opus-5-5", company) == "sonnet"


async def test_gateway_uses_engine_chosen_in_settings(company: None, db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    row = (await db.execute(select(Company))).scalars().one()
    row.settings_json = {**(row.settings_json or {}), "llm_backend": "claude-cli",
                         "engine_models": {"claude-cli": {"cheap": "haiku"}}}  # fmt: skip
    await db.commit()
    seen: dict[str, Any] = {}

    async def fake_stream(**kw: Any) -> Any:
        seen.update(kw)
        return cli_backend._message("Hello", kw["model"], cli_backend._usage({"input_tokens": 5, "output_tokens": 1}))

    monkeypatch.setattr(cli_backend, "stream", fake_stream)
    text, usage = await gateway.complete(model=get_settings().model_cheap, system="s", prompt="p", meta=gateway.CallMeta())
    assert text == "Hello" and seen["backend"] == "claude-cli" and seen["model"] == "haiku"
    assert usage.cost_usd == 0 and usage.model == "claude-cli:haiku"


async def test_claude_rate_limit_events_are_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    info = {"status": "allowed", "overageStatus": "rejected",
            "unifiedWindows": {"five_hour": {"utilization": 0.42, "resetsAt": 1796061600}, "seven_day": {"utilization": 0.1, "resetsAt": 1796400000}}}  # fmt: skip
    lines = [json.dumps({"type": "rate_limit_event", "rate_limit_info": info}),
             json.dumps({"type": "result", "is_error": False, "result": "OK", "usage": {}})]  # fmt: skip

    async def fake_run(args: list[str], stdin: bytes, cwd: str, on_line: Any, timeout: float) -> tuple[int, str]:
        for line in lines:
            await on_line(line)
        return 0, ""

    monkeypatch.setattr(cli_backend, "_run", fake_run)
    monkeypatch.setattr(cli_backend, "_binary", lambda name: "/usr/bin/claude")
    await engines.refresh_claude_limits()
    limits = engines.read_limits("claude-cli")
    assert limits and limits["windows"][0] == {"key": "five_hour", "label": "5-hour window", "used_percent": 42.0,
                                               "resets_at": "2026-11-30T18:00:00+00:00"}  # fmt: skip
    assert limits["windows"][1]["label"] == "Weekly" and limits["updated_at"]


class FakeAppServer:
    """Stands in for `codex app-server`: device-code login that completes when the test says so."""

    instances: ClassVar[list[FakeAppServer]] = []

    def __init__(self) -> None:
        self.notifications: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.calls: list[str] = []
        self.closed = False
        FakeAppServer.instances.append(self)

    async def start(self) -> None:
        self.calls.append("initialize")

    async def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> Any:
        self.calls.append(method)
        if method == "account/login/start":
            assert params == {"type": "chatgptDeviceCode"}
            return {"type": "chatgptDeviceCode", "loginId": "L1", "userCode": "ABCD-1234", "verificationUrl": "https://auth.openai.com/codex/device"}
        if method == "account/read":
            return {"account": {"type": "chatgpt", "email": "me@example.com", "planType": "plus", "workspaceName": None}}
        if method == "account/rateLimits/read":
            return {"rateLimits": {"primary": {"usedPercent": 66, "windowDurationMins": 300, "resetsAt": 1796059507},
                                   "secondary": {"usedPercent": 10, "windowDurationMins": 10080, "resetsAt": 1796463914},
                                   "credits": {"hasCredits": False}, "planType": "plus", "rateLimitReachedType": None}}  # fmt: skip
        if method == "model/list":
            return {"data": [{"id": "gpt-6.2-sol", "model": "gpt-6.2-sol", "displayName": "GPT-6.2-Sol", "description": "Fast", "hidden": False},
                             {"id": "secret", "hidden": True}]}  # fmt: skip
        return {}

    async def close(self) -> None:
        self.closed = True


async def test_codex_device_login_and_status(client: httpx.AsyncClient, admin: User, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeAppServer.instances.clear()
    monkeypatch.setattr(engines, "AppServer", FakeAppServer)
    monkeypatch.setattr(engines, "_binary", lambda engine: f"/usr/bin/{engine}")

    async def claude_off(refresh: bool = False) -> dict[str, Any]:
        return _status(False, [])

    monkeypatch.setattr(engines, "claude_status", claude_off)
    await login(client, admin.email)

    r = (await client.post("/api/engines/codex-cli/login", headers=ORIGIN)).json()
    assert r["state"] == "waiting" and r["user_code"] == "ABCD-1234" and r["url"].startswith("https://auth.openai.com")
    assert (await client.get("/api/engines/codex-cli/login")).json()["state"] == "waiting"

    await FakeAppServer.instances[0].notifications.put({"method": "account/login/completed", "params": {"loginId": "L1", "success": True}})
    for _ in range(50):
        await asyncio.sleep(0.01)
        if (await client.get("/api/engines/codex-cli/login")).json()["state"] == "done":
            break
    assert (await client.get("/api/engines/codex-cli/login")).json()["state"] == "done"
    assert FakeAppServer.instances[0].closed

    st = (await client.get("/api/engines?refresh=true")).json()["engines"]["codex-cli"]
    assert st["logged_in"] and st["account"]["plan"] == "plus"
    assert [w["label"] for w in st["limits"]["windows"]] == ["5-hour window", "Weekly"]
    assert st["limits"]["windows"][0]["used_percent"] == 66
    assert [m["id"] for m in st["models"]] == ["gpt-6.2-sol"]  # hidden models left out

    assert (await client.put("/api/engines/active", json={"engine": "codex-cli"}, headers=ORIGIN)).status_code == 200
    r = (await client.post("/api/engines/codex-cli/logout", headers=ORIGIN)).json()
    assert r["active"] == "api"  # disconnecting the active engine falls back to the API
    assert "account/logout" in FakeAppServer.instances[-1].calls


async def test_claude_browser_login_needs_linux_or_explains(client: httpx.AsyncClient, admin: User, monkeypatch: pytest.MonkeyPatch) -> None:
    await login(client, admin.email)
    monkeypatch.setattr(engines, "_binary", lambda engine: None)
    monkeypatch.setattr(engines.os, "name", "posix")
    monkeypatch.setattr(engines.sys, "platform", "linux")
    r = await client.post("/api/engines/claude-cli/login", headers=ORIGIN)
    assert r.status_code == 400 and "isn't installed" in r.json()["detail"]
    r = await client.post("/api/engines/claude-cli/login/code", json={"code": "abcd#efgh"}, headers=ORIGIN)
    assert r.status_code == 400 and "Click Connect" in r.json()["detail"]
