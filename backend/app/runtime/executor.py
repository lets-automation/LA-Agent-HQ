"""Runs one client-side tool call: validate input, enforce the agent's allowlist, call the handler (or, for
external tools, file an Approval instead)."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import ValidationError

import app.tools.all  # noqa: F401  (populate the tool registry)
from app.db.session import sessionmaker
from app.models import Agent
from app.services import approvals
from app.services import mcp as mcp_svc
from app.tools.base import ALWAYS_ALLOWED, REGISTRY, ToolContext, ToolError, granted

log = logging.getLogger(__name__)


WEB_TOOL_NAMES = ("web_search", "web_fetch")


async def _web_tool(agent: Agent | None, name: str, raw_input: Any) -> tuple[str, bool, str]:
    from app.llm import cli_backend

    if agent is None or name not in (agent.tools or []):
        return f"You are not allowed to use {name}.", True, f"{name} not allowed"
    args = raw_input if isinstance(raw_input, dict) else {}
    label = f"Searched web: {args.get('query', '')}" if name == "web_search" else f"Read web page: {args.get('url', '')}"
    try:
        return await cli_backend.web_lookup(name, args), False, label.strip()
    except cli_backend.CLIError as exc:
        return f"{name} failed: {exc}", True, f"{name} failed"


async def execute_tool(ctx: ToolContext, name: str, raw_input: Any) -> tuple[str, bool, str]:
    """Returns (result text for the model, is_error, status line for the UI)."""
    tool = REGISTRY.get(name)
    allow_key = name
    if tool is None and (found := await mcp_svc.find(name)) is not None:  # a connected app's tool
        server, mcp_tool = found
        if mcp_svc.policy_for(server, mcp_tool["name"]) == "off":
            return f"{name} is turned off for agents.", True, f"{name} is off"
        tool, allow_key = mcp_svc.make_tool(server, mcp_tool), f"{mcp_svc.AGENT_TOOL_PREFIX}{server.slug}"
    async with sessionmaker()() as db:
        agent = await db.get(Agent, ctx.agent_id)
    if tool is None and name in WEB_TOOL_NAMES:  # subscription engines: web tools run through a helper CLI call
        return await _web_tool(agent, name, raw_input)
    if tool is None:
        allowed = sorted(set(agent.tools or []) | set(ALWAYS_ALLOWED)) if agent else []
        return (f"Unknown tool: {name}. Your tools are: {', '.join(allowed)}. Call one of these exactly by name.", True,
                f"Unknown tool {name}")  # fmt: skip
    if agent is None or allow_key not in granted(agent):
        return f"You are not allowed to use {name}.", True, f"{name} not allowed"
    try:
        args = tool.input_model.model_validate(raw_input if isinstance(raw_input, dict) else {})
    except ValidationError as exc:
        errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return f"Invalid input for {name}: {errors}", True, f"{name}: invalid input"
    summary = tool.status(args) or f"Used {name}"
    if tool.side_effect == "external":  # never performed directly: the Board decides in Approvals
        try:
            if tool.pre_check is not None:
                await tool.pre_check(ctx, args)
        except ToolError as exc:
            return str(exc), True, f"{name} refused: {str(exc)[:120]}"
        approval = await approvals.submit(ctx, tool, args)
        return (
            f"Submitted for the Board's approval (request #{approval.id}). Nothing has been sent yet; it happens only if "
            "the Board approves, and you'll get the outcome in your inbox. Carry on with other work.",
            False,
            f"Asked for approval: {summary}",
        )
    try:
        return await tool.handler(ctx, args), False, summary
    except ToolError as exc:
        return str(exc), True, f"{name} failed: {str(exc)[:120]}"
    except Exception:  # noqa: BLE001 — never crash the run on a tool bug
        log.exception("tool %s crashed", name)
        return f"{name} failed due to an internal error.", True, f"{name} failed (internal error)"
