"""Connected apps over MCP (Model Context Protocol), with a per-tool policy: allow | ask | off.

- An admin adds a server (Streamable HTTP URL, or a stdio command such as `npx -y <server>`). Secrets are never
  stored: header/env values are `${ENV_VAR}` references, expanded from the server's environment (`.env`).
- "Refresh" connects, lists its tools and caches them. New tools default to `allow` when the server marks them
  read-only (`readOnlyHint`), else `ask`.
- Agents get a whole server by listing `mcp:<slug>` in their tools. Each tool becomes `mcp__<slug>__<tool>`:
  `allow` runs directly, `ask` goes to Approvals like any external action, and `off` is hidden.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.config import is_protected_env
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import McpServer
from app.tools.base import Tool, ToolContext, ToolError

log = logging.getLogger(__name__)

PREFIX = "mcp__"
AGENT_TOOL_PREFIX = "mcp:"
POLICIES = ("allow", "ask", "off")
SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
ENV_REF = re.compile(r"^\$\{([A-Z][A-Z0-9_]{1,80})\}$")
CALL_TIMEOUT_S = 120
CONNECT_TIMEOUT_S = 30
CACHE_TTL_S = 30.0
MAX_RESULT_CHARS = 20_000

_cache: tuple[float, dict[str, McpServer]] | None = None


class McpError(ValueError):
    """Plain-language problem for the UI or the agent."""


class McpArgs(BaseModel):
    """Arguments for an MCP tool: passed through as given (the server validates them against its schema)."""

    model_config = ConfigDict(extra="allow")


# --------------------------------------------------------------------------------------------- config


def check_secret_refs(values: dict[str, str], what: str) -> dict[str, str]:
    """Header/env values must be ${ENV_VAR} references (secrets live only in .env)."""
    out = {}
    for k, v in (values or {}).items():
        k, v = str(k).strip(), str(v).strip()
        if not k:
            continue
        m = ENV_REF.match(v)
        if not m:
            raise McpError(f"{what} '{k}': use a reference like ${{MY_TOKEN}} and put the real value in .env (secrets aren't stored in the app).")
        if is_protected_env(m.group(1)):
            raise McpError(f"{what} '{k}': {m.group(1)} is one of the app's own secrets and can't be sent to a connected app. Add a separate variable for it.")
        out[k] = v
    return out


def _expand(values: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, v in (values or {}).items():
        m = ENV_REF.match(v)
        name = m.group(1) if m else ""
        if not name or name not in os.environ:
            raise McpError(f"{name or v} isn't set in the server's .env.")
        if is_protected_env(name):  # also for apps saved before this rule existed
            raise McpError(f"{name} is one of the app's own secrets and can't be sent to a connected app.")
        out[k] = os.environ[name]
    return out


def tool_name(slug: str, tool: str) -> str:
    """Anthropic tool names: ^[a-zA-Z0-9_-]{1,64}$."""
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", tool)
    return f"{PREFIX}{slug}__{safe}"[:64]


def default_policy(tool: dict[str, Any]) -> str:
    return "allow" if tool.get("read_only") else "ask"


def policy_for(server: McpServer, tool: str) -> str:
    pol = (server.policies or {}).get(tool)
    if pol in POLICIES:
        return pol
    found = next((t for t in server.tools or [] if t.get("name") == tool), None)
    return default_policy(found) if found else "off"


# --------------------------------------------------------------------------------------------- connecting


def _transport(server: McpServer, extra_headers: dict[str, str] | None = None) -> Any:
    from mcp import StdioServerParameters

    if server.transport == "stdio":
        if not server.command:
            raise McpError("This connection has no command.")
        base_env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "APPDATA",
                                                                  "LOCALAPPDATA", "USERPROFILE", "NODE_EXTRA_CA_CERTS")}  # fmt: skip
        return StdioServerParameters(command=server.command, args=list(server.args or []), env={**base_env, **_expand(server.env or {})})
    if not server.url or not server.url.startswith(("https://", "http://")):
        raise McpError("This connection needs an http(s) URL.")
    headers = {**_expand(server.headers or {}), **(extra_headers or {})}
    if not headers:
        return server.url
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    return streamable_http_client(server.url, http_client=create_mcp_http_client(headers=headers))


def _client(server: McpServer, transport: Any = None) -> Any:
    from mcp import Client

    return Client(transport if transport is not None else _transport(server), read_timeout_seconds=CALL_TIMEOUT_S)


# Tests swap this to connect to an in-process MCPServer instead of a real transport.
TRANSPORT_OVERRIDE: dict[str, Any] = {}


async def _connect(server: McpServer) -> Any:
    """A client for the app, with the signed-in account's token when there is one (refreshed when needed)."""
    override = TRANSPORT_OVERRIDE.get(server.slug)
    if override is not None:
        return _client(server, override)
    from app.services import mcp_oauth

    return _client(server, _transport(server, await mcp_oauth.auth_headers(server)))


def _describe_exc(exc: BaseException) -> str:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:  # anyio wraps errors in task groups
        exc = exc.exceptions[0]
    text = str(exc) or exc.__class__.__name__
    return text[:300]


async def discover_auth(server: McpServer) -> dict[str, Any]:
    """What sign-in the server says it needs, from its public OAuth protected-resource metadata (RFC 9728).
    {} when it publishes none (no sign-in, or a token in the headers). Never raises."""
    if server.transport != "http" or not server.url:
        return {}
    from urllib.parse import urlsplit

    import httpx

    parts = urlsplit(server.url)
    base = f"{parts.scheme}://{parts.netloc}/.well-known/oauth-protected-resource"
    path = parts.path.rstrip("/")
    for url in ([f"{base}{path}"] if path else []) + [base]:
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                r = await client.get(url, headers={"Accept": "application/json"})
            data = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            continue
        if isinstance(data, dict) and data.get("authorization_servers"):
            issuer = str(data["authorization_servers"][0])
            return {"type": "oauth", "issuer": issuer, "provider": urlsplit(issuer).hostname or issuer,
                    "scopes": [str(s) for s in (data.get("scopes_supported") or [])][:50]}  # fmt: skip
    return {}


def signin_state(server: McpServer) -> str:
    """none = no sign-in needed · signed_in = signed in from the app · token = a token from .env in its headers ·
    required = sign-in needed."""
    if not (server.auth or {}).get("type"):
        return "none"
    if server.oauth_secret:
        return "signed_in"
    if any(k.lower() == "authorization" for k in (server.headers or {})):
        return "token"
    return "required"


async def discover(server: McpServer) -> list[dict[str, Any]]:
    """Connect and list the server's tools (raises McpError)."""
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            async with await _connect(server) as client:
                result = await client.list_tools()
    except McpError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise McpError(f"Couldn't connect to {server.label}: {_describe_exc(exc)}") from exc
    tools = []
    for t in result.tools:
        ann = t.annotations
        read_only = bool(getattr(ann, "read_only_hint", None) or getattr(ann, "readOnlyHint", None)) if ann else False
        destructive = bool(getattr(ann, "destructive_hint", None) or getattr(ann, "destructiveHint", None)) if ann else False
        schema = dict(t.input_schema or {"type": "object", "properties": {}})
        schema.pop("title", None)
        tools.append({"name": t.name, "description": (t.description or t.title or "")[:1000], "input_schema": schema,
                      "read_only": read_only, "destructive": destructive})  # fmt: skip
    return tools


def _result_text(result: Any) -> str:
    parts: list[str] = []
    for block in result.content or []:
        kind = getattr(block, "type", "")
        if kind == "text":
            parts.append(block.text)
        elif kind == "resource":
            res = getattr(block, "resource", None)
            parts.append(getattr(res, "text", None) or f"[resource {getattr(res, 'uri', '')}]")
        elif kind in ("image", "audio"):
            parts.append(f"[{kind} returned]")
        elif kind == "resource_link":
            parts.append(f"[link: {getattr(block, 'uri', '')}]")
    if not parts and getattr(result, "structured_content", None):
        import json

        parts.append(json.dumps(result.structured_content, ensure_ascii=False, default=str))
    text = "\n".join(parts).strip() or "(no output)"
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + "\n… (cut)"


async def call(server: McpServer, tool: str, arguments: dict[str, Any]) -> str:
    """Run one MCP tool. Errors reported by the server become ToolError (the agent sees them)."""
    try:
        async with asyncio.timeout(CALL_TIMEOUT_S + 10):
            async with await _connect(server) as client:
                result = await client.call_tool(tool, arguments)
    except McpError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"{server.label} didn't answer: {_describe_exc(exc)}") from exc
    text = _result_text(result)
    if getattr(result, "is_error", False):
        raise ToolError(f"{server.label} reported an error: {text[:2000]}")
    return text


# --------------------------------------------------------------------------------------------- catalogue for agents


async def servers(force: bool = False) -> dict[str, McpServer]:
    """Enabled servers by slug (short cache: each process reloads within CACHE_TTL_S of a change)."""
    global _cache
    if not force and _cache is not None and time.monotonic() - _cache[0] < CACHE_TTL_S:
        return _cache[1]
    async with sessionmaker()() as db:
        rows = {s.slug: s for s in (await db.execute(select(McpServer).where(McpServer.enabled.is_(True)))).scalars()}
    _cache = (time.monotonic(), rows)
    return rows


def invalidate() -> None:
    global _cache
    _cache = None


def split_name(name: str) -> tuple[str, str] | None:
    if not name.startswith(PREFIX):
        return None
    slug, _, rest = name[len(PREFIX) :].partition("__")
    return (slug, rest) if slug and rest else None


async def find(name: str) -> tuple[McpServer, dict[str, Any]] | None:
    """`mcp__slug__tool` -> (server, tool dict)."""
    parts = split_name(name)
    if parts is None:
        return None
    server = (await servers()).get(parts[0])
    if server is None:
        return None
    tool = next((t for t in server.tools or [] if tool_name(server.slug, t["name"]) == name), None)
    return (server, tool) if tool else None


async def agent_tool_defs(allowed: list[str]) -> list[dict[str, Any]]:
    """API tool definitions for the MCP servers an agent may use (tools with policy `off` are left out)."""
    slugs = sorted({a[len(AGENT_TOOL_PREFIX) :] for a in allowed if a.startswith(AGENT_TOOL_PREFIX)})
    if not slugs:
        return []
    out = []
    catalog = await servers()
    for slug in slugs:
        server = catalog.get(slug)
        if server is None:
            continue
        for t in server.tools or []:
            pol = policy_for(server, t["name"])
            if pol == "off":
                continue
            note = " (needs the Board's approval)" if pol == "ask" else ""
            out.append({"name": tool_name(slug, t["name"]),
                        "description": f"[{server.label}] {t.get('description') or t['name']}{note}"[:1024],
                        "input_schema": t.get("input_schema") or {"type": "object", "properties": {}}})  # fmt: skip
    return out


def make_tool(server: McpServer, tool: dict[str, Any]) -> Tool:
    """A registry-style Tool for an MCP tool (used by the executor and when an approval is performed)."""
    pol = policy_for(server, tool["name"])
    name = tool_name(server.slug, tool["name"])
    real = tool["name"]

    async def handler(_ctx: ToolContext, args: McpArgs) -> str:
        return await call(server, real, args.model_dump())

    def preview(args: McpArgs) -> str:
        import json

        return f"{server.label} → {real}\n\n{json.dumps(args.model_dump(), ensure_ascii=False, indent=1)[:3000]}"

    return Tool(name=name, description=tool.get("description") or real, input_model=McpArgs,
                side_effect="read" if pol == "allow" and tool.get("read_only") else "external" if pol == "ask" else "write",
                handler=handler, status=lambda _a: f"Used {server.label}: {real}", preview=preview)  # fmt: skip


async def refresh(server_id: int) -> McpServer:
    """Reconnect, re-list tools, keep existing policies; remember the error if it fails."""
    async with sessionmaker()() as db:
        server = await db.get(McpServer, server_id)
        if server is None:
            raise McpError("Connection not found.")
        found = await discover_auth(server)  # even when listing fails, show what sign-in it needs
        if found:  # keep what we know (signed-in account, registration) when the server just doesn't answer this time
            server.auth = {**(server.auth or {}), **found}
        try:
            server.tools = await discover(server)
            server.last_error = None
        except McpError as exc:
            server.last_error = str(exc)
            await db.commit()
            invalidate()
            raise
        server.policies = {t["name"]: (server.policies or {}).get(t["name"]) or default_policy(t) for t in server.tools}
        server.refreshed_at = utcnow()
        await db.commit()
        await db.refresh(server)
    invalidate()
    return server


def server_out(s: McpServer) -> dict[str, Any]:
    return {
        "id": s.id, "slug": s.slug, "label": s.label, "transport": s.transport, "url": s.url, "command": s.command,
        "args": s.args or [], "headers": s.headers or {}, "env": s.env or {}, "enabled": s.enabled,
        "tools": [{**{k: t.get(k) for k in ("name", "description", "read_only", "destructive")}, "policy": policy_for(s, t["name"])}
                  for t in s.tools or []],
        "last_error": s.last_error, "refreshed_at": s.refreshed_at.isoformat() if s.refreshed_at else None,
        "agent_tool": f"{AGENT_TOOL_PREFIX}{s.slug}", "auth": {k: v for k, v in (s.auth or {}).items() if k != "client"},
        "signin": signin_state(s), "host": _host(s), "oauth": _oauth_out(s),
    }  # fmt: skip


def _oauth_out(s: McpServer) -> dict[str, Any] | None:
    """What the page needs for a Sign in button (never the tokens)."""
    if not (s.auth or {}).get("issuer"):
        return None
    from app.services import mcp_oauth

    ok, why = mcp_oauth.ready(s)
    return {"provider": mcp_oauth.provider_name(s.auth["issuer"]), "ready": ok, "why": why, "account": (s.auth or {}).get("account"),
            "redirect_uri": mcp_oauth.redirect_uri()}  # fmt: skip


def _host(s: McpServer) -> str | None:
    from urllib.parse import urlsplit

    return urlsplit(s.url).hostname if s.transport == "http" and s.url else None
