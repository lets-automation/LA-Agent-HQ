"""Settings → Plugins → Connected apps (MCP). Admin only."""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import admin_user
from app.db import tenancy
from app.db.session import get_db
from app.models import Agent, AgentStatus, McpServer, User
from app.services import mcp as svc
from app.services import mcp_oauth

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class ServerIn(BaseModel):
    slug: str = Field(min_length=2, max_length=31)
    label: str = Field(min_length=2, max_length=120)
    transport: Literal["http", "stdio"] = "http"
    url: str | None = Field(default=None, max_length=500)
    command: str | None = Field(default=None, max_length=300)
    args: list[str] = Field(default_factory=list, max_length=40)
    headers: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)


class ServerPatch(BaseModel):
    label: str | None = Field(default=None, min_length=2, max_length=120)
    url: str | None = Field(default=None, max_length=500)
    command: str | None = Field(default=None, max_length=300)
    args: list[str] | None = Field(default=None, max_length=40)
    headers: dict[str, str] | None = None
    env: dict[str, str] | None = None
    enabled: bool | None = None


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


def _check(transport: str, url: str | None, command: str | None) -> None:
    if transport == "http" and not (url or "").startswith(("https://", "http://")):
        raise HTTPException(400, "Enter the server's URL (https://…).")
    if transport == "stdio" and not (command or "").strip():
        raise HTTPException(400, "Enter the command that starts the server (e.g. npx).")


async def _get(db: AsyncSession, server_id: int) -> McpServer:
    s = await db.get(McpServer, server_id)
    if s is None:
        raise HTTPException(404, "Connection not found.")
    return s


@router.get("")
async def list_servers(_: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return [svc.server_out(s) for s in (await db.execute(select(McpServer).order_by(McpServer.id))).scalars()]


@router.post("", status_code=201)
async def create(body: ServerIn, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    slug = body.slug.strip().lower()
    if not svc.SLUG_RE.match(slug):
        raise HTTPException(400, "Short name: lowercase letters, digits and _ (start with a letter), e.g. sheets.")
    if (await db.execute(select(McpServer.id).where(McpServer.slug == slug))).first():
        raise HTTPException(400, f"A connection called {slug} already exists.")
    _check(body.transport, body.url, body.command)
    try:
        headers, env = svc.check_secret_refs(body.headers, "Header"), svc.check_secret_refs(body.env, "Variable")
    except svc.McpError as exc:
        raise _bad(exc) from exc
    s = McpServer(slug=slug, label=body.label.strip(), transport=body.transport, url=(body.url or "").strip() or None,
                  command=(body.command or "").strip() or None, args=[a for a in body.args if a.strip()], headers=headers, env=env)  # fmt: skip
    db.add(s)
    await db.commit()
    try:  # connect right away so the Board sees the tools (or the error)
        s = await svc.refresh(s.id)
    except svc.McpError:
        await db.refresh(s)
    return svc.server_out(s)


@router.patch("/{server_id}")
async def update(server_id: int, body: ServerPatch, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    s = await _get(db, server_id)
    changes = body.model_dump(exclude_unset=True)
    try:
        if "headers" in changes:
            changes["headers"] = svc.check_secret_refs(changes["headers"] or {}, "Header")
        if "env" in changes:
            changes["env"] = svc.check_secret_refs(changes["env"] or {}, "Variable")
    except svc.McpError as exc:
        raise _bad(exc) from exc
    for k, v in changes.items():
        setattr(s, k, v.strip() if isinstance(v, str) else v)
    _check(s.transport, s.url, s.command)
    await db.commit()
    svc.invalidate()
    return svc.server_out(s)


@router.get("/{server_id}")
async def get_server(server_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """One connected app, plus which agents can use it (an agent gets a whole app via `mcp:<slug>` in its tools)."""
    s = await _get(db, server_id)
    grant = f"{svc.AGENT_TOOL_PREFIX}{s.slug}"
    agents = (await db.execute(select(Agent).where(Agent.status != AgentStatus.terminated).order_by(Agent.is_chief.desc(), Agent.name))).scalars()
    return svc.server_out(s) | {"agents": [{"id": a.id, "name": a.name, "avatar": a.avatar, "has_access": grant in (a.tools or [])} for a in agents]}


@router.post("/{server_id}/signin")
async def signin(server_id: int, user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Start "Sign in with …": returns the provider's consent URL for the browser to open."""
    s = await _get(db, server_id)
    if not await tenancy.is_primary(db):
        raise HTTPException(400, "Sign-in for connected apps is set up for your own company only.")
    try:
        url = await mcp_oauth.start(db, s, user.id)
    except mcp_oauth.OAuthError as exc:
        raise _bad(exc) from exc
    flag_modified(s, "auth")
    await db.commit()
    return {"url": url}


@router.delete("/{server_id}/signin", status_code=204)
async def signout(server_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    s = await _get(db, server_id)
    await mcp_oauth.sign_out(s)
    flag_modified(s, "auth")
    await db.commit()
    svc.invalidate()


@router.get("/oauth/callback")
async def oauth_callback(state: str = "", code: str = "", error: str = "", user: User = Depends(admin_user),
                         db: AsyncSession = Depends(get_db)) -> RedirectResponse:  # fmt: skip
    """Where the provider sends the browser back. Always lands on a page with a plain message."""
    pending = mcp_oauth._pending.get(state)
    back = f"/settings/apps/{pending['server_id']}" if pending else "/settings#plugins"
    if error or not code:
        mcp_oauth._pending.pop(state, None)
        return RedirectResponse(f"{back}?signin=cancelled", status_code=303)
    try:
        s = await mcp_oauth.finish(db, state, code, user.id)
    except mcp_oauth.OAuthError as exc:
        log.warning("connected-app sign-in failed: %s", exc)
        return RedirectResponse(f"{back}?signin=failed", status_code=303)
    flag_modified(s, "auth")
    await db.commit()
    svc.invalidate()
    try:  # list its tools again with the new sign-in
        await svc.refresh(s.id)
    except svc.McpError:
        pass
    return RedirectResponse(f"/settings/apps/{s.id}?signin=ok", status_code=303)


@router.post("/{server_id}/refresh")
async def refresh(server_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _get(db, server_id)
    try:
        return svc.server_out(await svc.refresh(server_id))
    except svc.McpError as exc:
        raise _bad(exc) from exc


class PoliciesIn(BaseModel):
    policies: dict[str, Literal["allow", "ask", "off"]]


@router.put("/{server_id}/policies")
async def set_policies(server_id: int, body: PoliciesIn, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    s = await _get(db, server_id)
    known = {t["name"] for t in s.tools or []}
    unknown = sorted(set(body.policies) - known)
    if unknown:
        raise HTTPException(400, f"Unknown tools: {', '.join(unknown)}. Refresh the connection first.")
    s.policies = {**(s.policies or {}), **body.policies}
    flag_modified(s, "policies")
    await db.commit()
    svc.invalidate()
    return svc.server_out(s)


@router.delete("/{server_id}", status_code=204)
async def delete(server_id: int, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    s = await _get(db, server_id)
    grant = f"{svc.AGENT_TOOL_PREFIX}{s.slug}"
    for agent in (await db.execute(select(Agent))).scalars():  # take the app away from every agent
        if grant in (agent.tools or []):
            agent.tools = [t for t in agent.tools if t != grant]
    await db.delete(s)
    await db.commit()
    svc.invalidate()
