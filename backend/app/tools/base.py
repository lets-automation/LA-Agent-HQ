"""Tool registry primitives.

A tool = name + description + pydantic input model (-> JSON schema) + side effect + async handler.
`read` tools run freely; `write` tools change internal state (logged); `external` tools never run directly —
the executor turns the call into an Approval; `handler` performs the action only after the Board approves it
(`services/approvals.py`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

SideEffect = Literal["read", "write", "external"]
Emit = Callable[[dict[str, Any]], Awaitable[None]]


async def _no_emit(_event: dict[str, Any]) -> None:
    return None


@dataclass
class ToolContext:
    """What a tool handler knows about the run it is part of."""

    agent_id: int
    run_id: int | None = None
    task_id: int | None = None
    conversation_id: int | None = None
    user_id: int | None = None
    # True while the Board is reading this run live in a chat (then answer directly instead of report_to_board).
    live_chat: bool = False
    emit: Emit = _no_emit
    # Set while an approved external action is being performed.
    approval_id: int | None = None
    # Inline chat cards produced during this run (persisted on the chat message).
    cards: list[dict[str, Any]] = field(default_factory=list)

    async def card(self, card: dict[str, Any]) -> None:
        """Show an inline card in the chat (if this run is attached to one)."""
        self.cards.append(card)
        await self.emit({"type": "card", "card": card})


class ToolError(Exception):
    """A tool failed in an expected way; the message is returned to the model as an error result."""


def founders_integration(what: str) -> None:
    """WhatsApp, email, LinkedIn and the Claude Code routine are set up in .env for the founder's own company.
    Client companies never send through them (hard rule 1). Raises ToolError for a client company."""
    from app.db import tenancy

    cid = tenancy.current_company.get()
    if cid is not None and not tenancy.is_primary_id(cid):
        raise ToolError(f"{what} is set up for the founder's own company only, so it can't be used for a client company. "
                        "Prepare the text and the Board sends it from the client's own account.")  # fmt: skip


Handler = Callable[[ToolContext, Any], Awaitable[str]]


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    side_effect: SideEffect
    handler: Handler
    # Short human status line for the UI, e.g. "Assigned task to Research Analyst".
    status: Callable[[Any], str] = lambda _args: ""
    # External tools: what the Board sees in Approvals before `handler` performs the action.
    preview: Callable[[Any], str] = lambda _args: ""
    # External tools: checked when the agent files the request (e.g. domain allowlist), so it hears "no" at once.
    pre_check: Callable[[ToolContext, Any], Awaitable[None]] | None = None

    def api_schema(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {"name": self.name, "description": self.description, "input_schema": schema}


REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    REGISTRY[tool.name] = tool
    return tool


# Anthropic server tools (run on Anthropic's side; read-only).
SERVER_TOOL_NAMES = ("web_search", "web_fetch")
# The dynamic-filtering variants need a recent Opus/Sonnet; other models get the basic versions.
_DYNAMIC_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-sonnet-5-5", "claude-sonnet-5")


def server_tool(name: str, model: str) -> dict[str, Any]:
    dynamic = model in _DYNAMIC_MODELS or model.startswith("claude-fable")
    if name == "web_search":
        return {"type": "web_search_20260209" if dynamic else "web_search_20250305", "name": "web_search", "max_uses": 5}
    return {"type": "web_fetch_20260209" if dynamic else "web_fetch_20250910", "name": "web_fetch", "max_uses": 5}


# Tools every agent gets, whatever its allowlist says.
ALWAYS_ALLOWED = ("team_list", "team_message", "history_search", "skill_propose", "make_slides", "make_spreadsheet")
# Tools every Chief gets (it leads missions).
CHIEF_TOOLS = ("mission_start", "watcher_create", "deep_research")


def granted(agent: Any) -> list[str]:
    """The tool names this agent may use: its allowlist + the always-on tools (+ the Chief's)."""
    extra = CHIEF_TOOLS if getattr(agent, "is_chief", False) else ()
    return sorted(set(agent.tools or []) | set(ALWAYS_ALLOWED) | set(extra))


def tools_for(allowed: list[str], model: str) -> list[dict[str, Any]]:
    """API tool definitions for an agent, in a stable order (keeps the prompt-cache prefix stable)."""
    out: list[dict[str, Any]] = []
    for name in sorted(set(allowed) | set(ALWAYS_ALLOWED)):
        if name in SERVER_TOOL_NAMES:
            out.append(server_tool(name, model))
        elif name in REGISTRY:
            out.append(REGISTRY[name].api_schema())
    return out
