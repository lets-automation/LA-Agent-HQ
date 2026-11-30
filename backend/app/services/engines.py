"""AI engines: which one runs the agents, sign-in from the browser, plan limits and model choice.

Engines: `api` (ANTHROPIC_API_KEY), `claude-cli` (Claude Code CLI on the founder's Claude plan), `codex-cli`
(OpenAI Codex CLI on the founder's ChatGPT plan). Same approach as the official VS Code extensions: we drive the
official CLI, which owns the login.

- Claude: `claude auth login` runs in a pseudo-terminal. We show its claude.ai link in Settings, the founder signs
  in, and the one-time code claude.ai shows is typed into Settings and passed straight to the CLI. It is never
  stored or logged. Account and models come from the CLI's SDK `initialize` control request. Usage limits come
  from the `rate_limit_event`s the CLI emits during calls (saved by `llm/cli_backend.py`).
- Codex: `codex app-server` (JSON-RPC over stdio, the protocol the Codex IDE extension uses). Device-code sign-in
  (`account/login/start` type `chatgptDeviceCode`): the founder opens chatgpt.com and enters the code shown in
  Settings, with nothing pasted back. Account, plan limits and models come from `account/read`,
  `account/rateLimits/read` and `model/list`.

The active engine and the per-tier model choice live in `Company.settings_json` (`llm_backend`,
`engine_models`); `.env` `LLM_BACKEND` / `CODEX_MODEL_*` are the defaults.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)

ENGINES = ("api", "claude-cli", "codex-cli")
CLI_ENGINES = ("claude-cli", "codex-cli")
TIERS = ("chief", "worker", "cheap")
STATUS_TTL = 60.0
MODELS_TTL = 600.0
LOGIN_TTL = 15 * 60.0

_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]|\x1b[=>]")
_URL = re.compile(r"https://[^\s\x07\x1b]+")


class EngineError(Exception):
    """Plain-language problem for the Settings page."""


# --------------------------------------------------------------------------------------------- choice


def active_engine(company: Any | None) -> str:
    """The engine agents run on: Settings choice, else LLM_BACKEND from .env. Client companies always use their own
    API key (never the founder's subscription)."""
    from app.db import tenancy

    if company is not None and not tenancy.is_primary_id(company.id):
        return "api"
    chosen = ((company.settings_json or {}).get("llm_backend") if company is not None else None) or ""
    value = (chosen or get_settings().llm_backend).strip().lower()
    return value if value in ENGINES else "api"


def tier_of(model: str) -> str:
    s = get_settings()
    if model == s.model_chief or "opus" in model or "fable" in model:
        return "chief"
    if model == s.model_cheap or "haiku" in model:
        return "cheap"
    return "worker"


def engine_model(engine: str, model: str, company: Any | None) -> str:
    """The model id to give the CLI for an agent whose stored model is `model` ('' = the CLI's default)."""
    chosen = (((company.settings_json or {}).get("engine_models") or {}).get(engine) or {}) if company is not None else {}
    picked = str(chosen.get(tier_of(model)) or "")
    if picked:
        return picked
    s = get_settings()
    if engine == "codex-cli":
        if not model.startswith("claude"):
            return model
        return {"chief": s.codex_model_chief, "worker": s.codex_model_worker, "cheap": s.codex_model_cheap}[tier_of(model)]
    return model if model.startswith("claude") else ""


# --------------------------------------------------------------------------------------------- limits store


def _limits_path() -> Path:
    return Path(get_settings().files_dir) / ".engine-limits.json"


def read_limits(engine: str) -> dict[str, Any] | None:
    try:
        return json.loads(_limits_path().read_text(encoding="utf-8")).get(engine)
    except (OSError, ValueError):
        return None


def save_limits(engine: str, data: dict[str, Any]) -> None:
    """Remember the latest plan-limit snapshot (shared by api + worker through FILES_DIR)."""
    path = _limits_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}
        current[engine] = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(current), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.warning("could not save engine limits", exc_info=True)


def _iso(ts: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).isoformat() if ts else None
    except (TypeError, ValueError, OSError):
        return None


def claude_limits_from_event(info: dict[str, Any]) -> dict[str, Any]:
    """`rate_limit_event.rate_limit_info` -> our snapshot shape."""
    labels = {"five_hour": "5-hour window", "seven_day": "Weekly", "seven_day_opus": "Weekly (Opus)",
              "seven_day_sonnet": "Weekly (Sonnet)"}  # fmt: skip
    windows = []
    for key, w in (info.get("unifiedWindows") or {}).items():
        if isinstance(w, dict) and w.get("utilization") is not None:
            windows.append({"key": key, "label": labels.get(key, key.replace("_", " ").capitalize()),
                            "used_percent": round(float(w["utilization"]) * 100, 1), "resets_at": _iso(w.get("resetsAt"))})  # fmt: skip
    return {"status": info.get("status"), "windows": windows, "overage": info.get("overageStatus"),
            "resets_at": _iso(info.get("resetsAt"))}  # fmt: skip


def _codex_limits(res: dict[str, Any]) -> dict[str, Any]:
    rl = res.get("rateLimits") or {}

    def label(mins: Any, fallback: str) -> str:
        m = int(mins or 0)
        if m == 300:
            return "5-hour window"
        if m == 10080:
            return "Weekly"
        return f"{m // 60}-hour window" if m and m % 60 == 0 else fallback

    windows = []
    for key in ("primary", "secondary"):
        w = rl.get(key)
        if isinstance(w, dict) and w.get("usedPercent") is not None:
            windows.append({"key": key, "label": label(w.get("windowDurationMins"), key.capitalize()),
                            "used_percent": float(w["usedPercent"]), "resets_at": _iso(w.get("resetsAt"))})  # fmt: skip
    credits = rl.get("credits") or {}
    return {"status": "limited" if rl.get("rateLimitReachedType") else "allowed", "windows": windows,
            "plan": rl.get("planType"), "credits": credits.get("balance") if credits.get("hasCredits") else None}  # fmt: skip


# --------------------------------------------------------------------------------------------- processes


def _env() -> dict[str, str]:
    from app.llm.cli_backend import _env as cli_env  # same minimal environment as model calls

    env = cli_env()
    env.setdefault("TERM", "dumb")
    env["COLUMNS"] = "4000"
    env["BROWSER"] = "/bin/false" if os.name != "nt" else env.get("BROWSER", "")
    return env


def _binary(engine: str) -> str | None:
    s = get_settings()
    return shutil.which(s.claude_cli_path if engine == "claude-cli" else s.codex_cli_path)


async def _run(args: list[str], timeout: float = 30) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(*args, env=_env(), stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)  # fmt: skip
    except OSError as exc:
        raise EngineError(f"Couldn't start {Path(args[0]).name}: {exc.strerror or exc}") from exc
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise EngineError("The CLI didn't answer in time.") from None
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


class AppServer:
    """Minimal JSON-RPC client for `codex app-server` (newline-delimited JSON over stdio)."""

    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self._id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self.notifications: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._reader: asyncio.Task[None] | None = None

    async def start(self) -> None:
        binary = _binary("codex-cli")
        if not binary:
            raise EngineError("The Codex CLI isn't installed on the server.")
        try:
            self.proc = await asyncio.create_subprocess_exec(
                binary, "app-server", env=_env(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=16 * 1024 * 1024,
            )  # fmt: skip
        except OSError as exc:
            raise EngineError(f"Couldn't start the Codex CLI: {exc.strerror or exc}") from exc
        self._reader = asyncio.create_task(self._read())
        await self.request("initialize", {"clientInfo": {"name": "la_agent_hq", "title": "LA Agent HQ", "version": "1"}})
        await self._send({"method": "initialized"})

    async def _send(self, msg: dict[str, Any]) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        await self.proc.stdin.drain()

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout
        while line := await self.proc.stdout.readline():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if "id" in msg and ("result" in msg or "error" in msg):
                fut = self._pending.pop(msg["id"], None)
                if fut and not fut.done():
                    fut.set_result(msg)
            elif "method" in msg:
                await self.notifications.put(msg)
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(EngineError("The Codex app server stopped."))

    async def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> Any:
        self._id += 1
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[self._id] = fut
        msg: dict[str, Any] = {"id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        await self._send(msg)
        try:
            res = await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            raise EngineError(f"Codex didn't answer ({method}).") from None
        if "error" in res:
            raise EngineError(str((res["error"] or {}).get("message") or res["error"]))
        return res.get("result")

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()
        if self._reader:
            self._reader.cancel()


# --------------------------------------------------------------------------------------------- login sessions


@dataclass
class LoginSession:
    engine: str
    started: float = field(default_factory=time.monotonic)
    state: str = "starting"  # starting | waiting | verifying | done | failed | cancelled
    url: str | None = None
    user_code: str | None = None  # Codex device code (shown to the founder)
    error: str | None = None
    # Claude (pty)
    pid: int | None = None
    fd: int | None = None
    output: str = ""
    # Codex
    server: AppServer | None = None
    login_id: str | None = None
    task: asyncio.Task[None] | None = None

    def public(self) -> dict[str, Any]:
        return {"engine": self.engine, "state": self.state, "url": self.url, "user_code": self.user_code, "error": self.error,
                "expires_in": max(0, int(LOGIN_TTL - (time.monotonic() - self.started)))}  # fmt: skip


_logins: dict[str, LoginSession] = {}
_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_models_cache: dict[str, tuple[float, list[dict[str, Any]], list[dict[str, Any]]]] = {}


def login_state(engine: str) -> dict[str, Any] | None:
    sess = _logins.get(engine)
    if sess is None:
        return None
    if sess.state in ("starting", "waiting", "verifying") and time.monotonic() - sess.started > LOGIN_TTL:
        asyncio.get_event_loop().create_task(cancel_login(engine, "expired"))
        sess.state, sess.error = "failed", "The sign-in link expired. Start again."
    return sess.public()


def _claude_reader(sess: LoginSession) -> None:
    """Thread: collect the login process's terminal output."""
    assert sess.fd is not None
    while True:
        try:
            chunk = os.read(sess.fd, 65536)
        except OSError:
            break
        if not chunk:
            break
        sess.output = (sess.output + chunk.decode("utf-8", "replace"))[-20000:]


def _claude_exit(sess: LoginSession) -> int | None:
    if sess.pid is None:
        return None
    try:
        pid, status = os.waitpid(sess.pid, os.WNOHANG)
    except ChildProcessError:
        return 0 if sess.state == "done" else 1
    if pid == 0:
        return None
    sess.pid = None
    return os.waitstatus_to_exitcode(status)


async def start_claude_login() -> dict[str, Any]:
    if os.name == "nt" or sys.platform == "win32":
        raise EngineError("Browser sign-in runs on the server (Docker/Linux). On this Windows dev machine, run `claude auth login` once in a terminal.")
    binary = _binary("claude-cli")
    if not binary:
        raise EngineError("The Claude Code CLI isn't installed on the server.")
    await cancel_login("claude-cli")
    import pty  # Linux only

    sess = LoginSession(engine="claude-cli")
    env = _env()
    pid, fd = pty.fork()
    if pid == 0:  # child
        try:
            os.execve(binary, [binary, "auth", "login", "--claudeai"], env)
        finally:
            os._exit(127)
    sess.pid, sess.fd = pid, fd
    _logins["claude-cli"] = sess
    threading.Thread(target=_claude_reader, args=(sess,), daemon=True).start()
    for _ in range(100):  # up to ~20 s for the link
        await asyncio.sleep(0.2)
        clean = _ANSI.sub("", sess.output)
        urls = _URL.findall(clean)
        if urls:
            sess.url, sess.state = urls[-1], "waiting"
            return sess.public()
        if _claude_exit(sess) is not None:
            break
    tail = _ANSI.sub("", sess.output).strip()[-300:]
    await cancel_login("claude-cli")
    raise EngineError(f"Claude didn't give a sign-in link. {tail}".strip())


async def submit_claude_code(code: str) -> dict[str, Any]:
    sess = _logins.get("claude-cli")
    if sess is None or sess.fd is None or sess.state not in ("waiting", "failed"):
        raise EngineError("No Claude sign-in is waiting for a code. Click Connect again.")
    code = code.strip()
    if not code or len(code) > 2000 or any(c in code for c in "\r\n"):
        raise EngineError("That doesn't look like the code from claude.ai.")
    sess.state, sess.error = "verifying", None
    before = len(sess.output)
    os.write(sess.fd, code.encode() + b"\r")
    for _ in range(150):  # up to 30 s
        await asyncio.sleep(0.2)
        exit_code = _claude_exit(sess)
        if exit_code is not None:
            if exit_code == 0:
                sess.state = "done"
                _status_cache.pop("claude-cli", None)
                _models_cache.pop("claude-cli", None)
                await cancel_login("claude-cli", keep_state=True)
                return sess.public()
            break
        recent = _ANSI.sub("", sess.output[before:]).lower()
        if any(k in recent for k in ("invalid", "error", "failed", "expired")) and "paste code" in recent:
            break
    tail = _ANSI.sub("", sess.output[before:]).strip().splitlines()
    sess.state, sess.error = "failed", (tail[-1][:200] if tail else "Sign-in failed. Start again and use the newest code.")
    if _claude_exit(sess) is not None or sess.pid is None:
        await cancel_login("claude-cli", keep_state=True)
    return sess.public()


async def _codex_watch(sess: LoginSession) -> None:
    assert sess.server is not None
    try:
        while True:
            msg = await asyncio.wait_for(sess.server.notifications.get(), LOGIN_TTL)
            if msg.get("method") == "account/login/completed":
                params = msg.get("params") or {}
                if params.get("loginId") not in (None, sess.login_id):
                    continue
                if params.get("success"):
                    sess.state = "done"
                else:
                    sess.state, sess.error = "failed", str(params.get("error") or "Sign-in failed.")
                break
    except TimeoutError:
        sess.state, sess.error = "failed", "The sign-in code expired. Start again."
    except asyncio.CancelledError:
        raise
    finally:
        _status_cache.pop("codex-cli", None)
        _models_cache.pop("codex-cli", None)
        server, sess.server = sess.server, None
        if server is not None:
            await server.close()


async def start_codex_login() -> dict[str, Any]:
    await cancel_login("codex-cli")
    sess = LoginSession(engine="codex-cli")
    server = AppServer()
    try:
        await server.start()
        res = await server.request("account/login/start", {"type": "chatgptDeviceCode"})
    except Exception:
        await server.close()
        raise
    sess.server, sess.login_id = server, res.get("loginId")
    sess.url, sess.user_code, sess.state = res.get("verificationUrl"), res.get("userCode"), "waiting"
    sess.task = asyncio.create_task(_codex_watch(sess))
    _logins["codex-cli"] = sess
    return sess.public()


async def cancel_login(engine: str, reason: str = "cancelled", *, keep_state: bool = False) -> None:
    sess = _logins.get(engine)
    if sess is None:
        return
    if sess.pid is not None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(sess.pid, 9)
        _claude_exit(sess)
    if sess.fd is not None:
        with contextlib.suppress(OSError):
            os.close(sess.fd)
        sess.fd = None
    if sess.task is not None and not sess.task.done():
        sess.task.cancel()
    server, sess.server = sess.server, None
    if server is not None:
        with contextlib.suppress(Exception):
            if sess.login_id:
                await server.request("account/login/cancel", {"loginId": sess.login_id}, timeout=5)
        await server.close()
    if not keep_state:
        if sess.state not in ("done", "failed"):
            sess.state = "cancelled" if reason == "cancelled" else "failed"
        _logins.pop(engine, None)


async def logout(engine: str) -> None:
    await cancel_login(engine)
    if engine == "claude-cli":
        binary = _binary(engine)
        if binary:
            await _run([binary, "auth", "logout"])
    elif engine == "codex-cli":
        server = AppServer()
        try:
            await server.start()
            await server.request("account/logout")
        finally:
            await server.close()
    _status_cache.pop(engine, None)
    _models_cache.pop(engine, None)


# --------------------------------------------------------------------------------------------- status


async def _claude_initialize() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Ask the CLI (SDK control protocol) which models this plan can use + the account."""
    binary = _binary("claude-cli")
    assert binary
    proc = await asyncio.create_subprocess_exec(
        binary, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--tools", "",
        "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
        env=_env(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        limit=16 * 1024 * 1024,
    )  # fmt: skip
    assert proc.stdin and proc.stdout
    try:
        proc.stdin.write(b'{"type":"control_request","request_id":"hq-init","request":{"subtype":"initialize"}}\n')
        await proc.stdin.drain()

        async def read() -> dict[str, Any]:
            while line := await proc.stdout.readline():  # type: ignore[union-attr]
                with contextlib.suppress(ValueError):
                    msg = json.loads(line)
                    if msg.get("type") == "control_response":
                        return (msg.get("response") or {}).get("response") or {}
            return {}

        res = await asyncio.wait_for(read(), 30)
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()

    def model(m: dict[str, Any]) -> dict[str, Any]:
        return {"id": m.get("value"), "name": m.get("displayName") or m.get("value"), "description": m.get("description") or "",
                "resolved": m.get("resolvedModel")}  # fmt: skip

    models = [model(m) for m in res.get("models") or [] if m.get("value") and m.get("value") != "default"]
    unavailable = [model(m) for m in res.get("unavailable_models") or [] if isinstance(m, dict) and m.get("value")]
    return models, unavailable, res.get("account") or {}


async def claude_status(refresh: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"installed": bool(_binary("claude-cli")), "logged_in": False, "account": None, "models": [],
                           "unavailable_models": [], "limits": read_limits("claude-cli")}  # fmt: skip
    if not out["installed"]:
        return out
    binary = _binary("claude-cli")
    assert binary
    try:
        _code, stdout, _err = await _run([binary, "auth", "status", "--json"])
        st = json.loads(stdout[stdout.find("{") :]) if "{" in stdout else {}
    except (EngineError, ValueError):
        st = {}
    out["logged_in"] = bool(st.get("loggedIn")) and st.get("authMethod") in ("claude.ai", "oauth_token", None)
    if not out["logged_in"]:
        return out
    out["account"] = {"email": st.get("email"), "plan": st.get("subscriptionType"), "org": st.get("orgName")}
    cached = _models_cache.get("claude-cli")
    if cached and not refresh and time.monotonic() - cached[0] < MODELS_TTL:
        out["models"], out["unavailable_models"] = cached[1], cached[2]
    else:
        try:
            models, unavailable, account = await _claude_initialize()
            _models_cache["claude-cli"] = (time.monotonic(), models, unavailable)
            out["models"], out["unavailable_models"] = models, unavailable
            if account.get("subscriptionType"):
                out["account"]["plan"] = account["subscriptionType"]
        except Exception:  # noqa: BLE001
            log.warning("claude initialize failed", exc_info=True)
    return out


async def codex_status(refresh: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"installed": bool(_binary("codex-cli")), "logged_in": False, "account": None, "models": [],
                           "unavailable_models": [], "limits": None}  # fmt: skip
    if not out["installed"]:
        return out
    server = AppServer()
    try:
        await server.start()
        acc = (await server.request("account/read", {"refreshToken": False})) or {}
        account = acc.get("account") or {}
        if account.get("type") != "chatgpt":
            return out
        out["logged_in"] = True
        out["account"] = {"email": account.get("email"), "plan": account.get("planType"), "org": account.get("workspaceName")}
        with contextlib.suppress(EngineError):
            limits = _codex_limits(await server.request("account/rateLimits/read") or {})
            save_limits("codex-cli", limits)  # the plan-limit guard reads it from there
            out["limits"] = {**limits, "updated_at": datetime.now(timezone.utc).isoformat()}
        cached = _models_cache.get("codex-cli")
        if cached and not refresh and time.monotonic() - cached[0] < MODELS_TTL:
            out["models"] = cached[1]
        else:
            with contextlib.suppress(EngineError):
                res = await server.request("model/list", {}) or {}
                models = [{"id": m.get("id") or m.get("model"), "name": m.get("displayName") or m.get("id"),
                           "description": m.get("description") or "", "resolved": m.get("model")}
                          for m in res.get("data") or [] if not m.get("hidden")]  # fmt: skip
                _models_cache["codex-cli"] = (time.monotonic(), models, [])
                out["models"] = models
    except EngineError as exc:
        out["error"] = str(exc)
    finally:
        await server.close()
    return out


async def engine_status(engine: str, refresh: bool = False) -> dict[str, Any]:
    cached = _status_cache.get(engine)
    if cached and not refresh and time.monotonic() - cached[0] < STATUS_TTL:
        data = dict(cached[1])
    else:
        data = await (claude_status(refresh) if engine == "claude-cli" else codex_status(refresh))
        _status_cache[engine] = (time.monotonic(), data)
    if engine == "claude-cli":
        data["limits"] = read_limits("claude-cli")  # updated by every call; always read fresh
    data["login"] = login_state(engine)
    return data


async def refresh_claude_limits() -> None:
    """One tiny call on the cheapest model so the CLI reports the current plan limits."""
    from app.llm import cli_backend

    await cli_backend.stream(backend="claude-cli", model="haiku", system="Reply with OK.",
                             messages=[{"role": "user", "content": "ping"}], tools=None, on_text=None, on_block_start=None)  # fmt: skip


# --------------------------------------------------------------------------------------------- plan-limit guard

GUARD_DEFAULTS: dict[str, Any] = {"fallback": [], "warn_percent": 80, "hold_percent": 90, "switch_percent": 98}
LIMITED_MINUTES = 15  # a limit error with no reset time keeps the engine marked "limited" this long
ENGINE_NAMES = {"api": "API key", "claude-cli": "Claude plan", "codex-cli": "ChatGPT plan"}


def guard_settings(company: Any | None) -> dict[str, Any]:
    raw = ((company.settings_json or {}).get("plan_guard") if company is not None else None) or {}
    out = {**GUARD_DEFAULTS, **{k: v for k, v in raw.items() if k in GUARD_DEFAULTS}}
    out["fallback"] = [e for e in out["fallback"] if e in ENGINES]
    return out


def _parse(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def plan_state(engine: str) -> dict[str, Any]:
    """Latest known plan usage for a CLI engine: highest live window, and whether the plan is out right now."""
    state: dict[str, Any] = {"engine": engine, "used_percent": 0.0, "window": None, "resets_at": None, "limited": False}
    if engine not in CLI_ENGINES:
        return state
    limits = read_limits(engine) or {}
    now = datetime.now(timezone.utc)
    live = [w for w in limits.get("windows") or [] if (_parse(w.get("resets_at")) or now) >= now]
    if live:
        top = max(live, key=lambda w: float(w.get("used_percent") or 0))
        state.update(used_percent=float(top.get("used_percent") or 0), window=top.get("label"), resets_at=top.get("resets_at"))
    status = str(limits.get("status") or "").lower()
    if status in ("rejected", "limited", "blocked"):
        until = _parse(limits.get("resets_at")) or _parse(state["resets_at"])
        updated = _parse(limits.get("updated_at"))
        if until is None and updated is not None:
            until = updated + timedelta(minutes=LIMITED_MINUTES)
        if until is not None and until > now:
            state.update(limited=True, resets_at=until.isoformat())
    if state["used_percent"] >= 100:
        state["limited"] = True
    return state


def mark_limited(engine: str) -> None:
    """A call failed with a plan-limit error: remember it so the guard switches or holds."""
    current = dict(read_limits(engine) or {})
    current.pop("updated_at", None)
    save_limits(engine, {**current, "status": "limited"})


async def engine_available(engine: str) -> bool:
    if engine == "api":
        key = get_settings().anthropic_api_key
        return bool(key) and key.startswith("sk-ant-api")
    if engine not in CLI_ENGINES or plan_state(engine)["limited"]:
        return False
    try:
        return bool((await engine_status(engine)).get("logged_in"))
    except Exception:  # noqa: BLE001
        return False


async def route(company: Any | None) -> dict[str, Any]:
    """Which engine the next call should use, given plan usage and the fallback list.

    fallback = active plan at/over `switch_percent` (or out) and a fallback engine is usable -> use it
    hold     = active plan at/over `hold_percent` with no usable fallback -> scheduled work waits
    limited  = active plan is out with no usable fallback -> calls are refused with a plain message
    """
    active = active_engine(company)
    g = guard_settings(company)
    st = plan_state(active)
    out: dict[str, Any] = {"active": active, "engine": active, "fallback": False, "hold": False, "limited": False,
                           "warn": False, "used_percent": st["used_percent"], "window": st["window"], "resets_at": st["resets_at"]}  # fmt: skip
    if active not in CLI_ENGINES:
        return out
    if st["limited"] or st["used_percent"] >= g["switch_percent"]:
        for fb in g["fallback"]:
            if fb != active and await engine_available(fb):
                return {**out, "engine": fb, "fallback": True}
    out["limited"] = st["limited"]
    out["hold"] = st["limited"] or st["used_percent"] >= g["hold_percent"]
    out["warn"] = st["used_percent"] >= g["warn_percent"]
    return out


def _local_time(iso: str | None) -> str:
    from zoneinfo import ZoneInfo

    dt = _parse(iso)
    if dt is None:
        return "later"
    local = dt.astimezone(ZoneInfo(get_settings().timezone))
    today = datetime.now(local.tzinfo).date()
    return local.strftime("%H:%M") if local.date() == today else local.strftime("%a %d %b, %H:%M")


def limit_message(r: dict[str, Any]) -> str:
    return (f"Your {ENGINE_NAMES[r['active']]}'s usage limit is reached (resets {_local_time(r['resets_at'])} IST). "
            "Add a fallback engine in Settings → AI engine, or wait for the reset.")  # fmt: skip


async def plan_alerts(r: dict[str, Any]) -> None:
    """Fire (deduped) Board alerts for the current routing state."""
    from app.services import alerts

    name, resets = ENGINE_NAMES.get(r["active"], r["active"]), r.get("resets_at") or "na"
    when = _local_time(r.get("resets_at"))
    pct = f"{round(r.get('used_percent') or 0)}%"
    window = (r.get("window") or "usage").lower()
    if r["fallback"]:
        await alerts.fire(f"plan:{r['active']}:{resets}:fallback", kind="plan_limit", level="warning", link="/settings",
                          title=f"Agents switched to your {ENGINE_NAMES[r['engine']]}",
                          body=f"Your {name} is at {pct} of its {window} limit. Agents use the {ENGINE_NAMES[r['engine']]} "
                               f"until it resets at {when} IST.")  # fmt: skip
    elif r["limited"]:
        await alerts.fire(f"plan:{r['active']}:{resets}:limited", kind="plan_limit", level="critical", link="/settings",
                          title=f"{name} limit reached", body=limit_message(r))  # fmt: skip
    elif r["hold"]:
        await alerts.fire(f"plan:{r['active']}:{resets}:hold", kind="plan_limit", level="warning", link="/settings",
                          title=f"Scheduled agent work paused: {name} at {pct}",
                          body=f"Heartbeats and duties wait until the {window} resets at {when} IST. Chats and tasks you "
                               "give still run.")  # fmt: skip
    elif r["warn"]:
        await alerts.fire(f"plan:{r['active']}:{resets}:warn", kind="plan_limit", level="info", link="/settings",
                          title=f"{name} at {pct} of its {window} limit", body=f"Resets at {when} IST.")  # fmt: skip
