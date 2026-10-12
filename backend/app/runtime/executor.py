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
from app.tools.base import REGISTRY, ToolContext, ToolError

log = logging.getLogger(__name__)


async def execute_tool(ctx: ToolContext, name: str, raw_input: Any) -> tuple[str, bool, str]:
    """Returns (result text for the model, is_error, status line for the UI)."""
    tool = REGISTRY.get(name)
    if tool is None:
        return f"Unknown tool: {name}", True, f"Unknown tool {name}"
    async with sessionmaker()() as db:
        agent = await db.get(Agent, ctx.agent_id)
    if agent is None or name not in agent.tools:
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
