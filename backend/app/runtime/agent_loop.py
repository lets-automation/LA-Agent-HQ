"""The agent harness: Messages API + tool use, until the model is done or a limit is hit.

Streams text and tool activity through `ctx.emit` (chat SSE / activity feed). Reasoning stays hidden; the UI
only sees answer text and short status lines for actions.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app import obs
from app.config import get_settings
from app.llm import gateway
from app.llm.gateway import CallMeta, LLMError
from app.runtime.executor import execute_tool
from app.tools.base import ToolContext

log = logging.getLogger(__name__)

MAX_PAUSE_CONTINUATIONS = 5


@dataclass
class LoopResult:
    text: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0
    error: str | None = None
    stop: str = "end_turn"  # end_turn | max_steps | timeout | refusal | error
    retryable: bool = True  # False for failures a retry can't fix (paused, budget, plan limit, missing key/login)
    refused: bool = False  # the gateway refused (budget used up / paused): the Board already has an alert for that


NOT_RETRYABLE_HINTS = ("api key", "signed in", "usage limit", "not allowed", "paused", "budget", "isn't set", "has no anthropic")


def is_retryable(exc: Exception) -> bool:
    from app.llm.gateway import BudgetExceeded

    return not isinstance(exc, BudgetExceeded) and not any(h in str(exc).lower() for h in NOT_RETRYABLE_HINTS)


def _clip(value: Any, limit: int = 600) -> str:
    """Compact preview of a tool input/output for the run log."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _server_step_summary(block: Any) -> str:
    inp = block.input if isinstance(block.input, dict) else {}
    if block.name == "web_search":
        return f"Searched web: {inp.get('query', '')}".strip()
    if block.name == "web_fetch":
        return f"Read web page: {inp.get('url', '')}".strip()
    return f"Used {block.name}"


async def run_loop(
    ctx: ToolContext,
    *,
    model: str,
    system: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    purpose: str = "chat",
) -> LoopResult:
    """Run one agent turn to completion inside an `invoke_agent` span. `messages` is extended in place."""
    with obs.span(f"invoke_agent {purpose}", **{"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.id": str(ctx.agent_id),
                                                "gen_ai.request.model": model, "la.purpose": purpose, "la.run_id": ctx.run_id}) as sp:  # fmt: skip
        result = await _run_loop(ctx, model=model, system=system, messages=messages, tools=tools, purpose=purpose)
        obs.set_attrs(sp, **{"la.steps": len(result.steps), "la.cost_usd": result.cost_usd, "la.stop": result.stop})
        if result.error:
            obs.mark_error(sp, result.error)
        return result


async def _run_loop(
    ctx: ToolContext,
    *,
    model: str,
    system: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    purpose: str = "chat",
) -> LoopResult:
    s = get_settings()
    result = LoopResult()
    started = time.monotonic()
    texts: list[str] = []
    meta = CallMeta(agent_id=ctx.agent_id, task_id=ctx.task_id, run_id=ctx.run_id,
                    conversation_id=ctx.conversation_id, purpose=purpose)  # fmt: skip
    steps_used = 0
    pauses = 0

    async def on_text(delta: str) -> None:
        await ctx.emit({"type": "text", "text": delta})

    async def on_block_start(block: Any) -> None:
        if block.type in ("server_tool_use", "tool_use"):
            label = {"web_search": "Searching the web…", "web_fetch": "Reading a web page…"}.get(block.name, f"Using {block.name}…")
            await ctx.emit({"type": "step", "id": block.id, "tool": block.name, "summary": label, "status": "running"})

    while True:
        if time.monotonic() - started > s.max_run_minutes * 60:
            result.stop = "timeout"
            result.error = f"Stopped: the run hit the {s.max_run_minutes}-minute limit."
            break
        if texts and not texts[-1].endswith("\n"):
            await on_text("\n\n")  # separate text from consecutive model calls
            texts.append("\n\n")
        try:
            final, usage = await gateway.stream(model=model, system=system, messages=messages, tools=tools or None,
                                                meta=meta, on_text=on_text, on_block_start=on_block_start)  # fmt: skip
        except LLMError as exc:
            result.error, result.stop, result.retryable = str(exc), "error", is_retryable(exc)
            result.refused = isinstance(exc, gateway.BudgetExceeded)
            break
        result.cost_usd += usage.cost_usd
        messages.append({"role": "assistant", "content": final.content})

        for block in final.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "server_tool_use":
                step = {"id": block.id, "tool": block.name, "summary": _server_step_summary(block), "status": "done",
                        "input": _clip(block.input)}  # fmt: skip
                result.steps.append(step)
                await ctx.emit({"type": "step", **step})

        if final.stop_reason == "refusal":
            result.stop = "refusal"
            msg = "I can't help with that request."
            texts.append(msg)
            await on_text(msg)
            break
        if final.stop_reason == "pause_turn":  # long server-tool turn; resend to continue
            pauses += 1
            if pauses > MAX_PAUSE_CONTINUATIONS:
                result.stop = "max_steps"
                break
            continue

        tool_uses = [b for b in final.content if b.type == "tool_use"]
        if not tool_uses:
            break
        if final.stop_reason == "max_tokens":
            result.stop, result.error = "error", "The answer was too long and got cut off."
            break

        tool_results: list[dict[str, Any]] = []
        for block in tool_uses:
            step_t0, step_at = time.monotonic(), datetime.now(UTC).isoformat()
            steps_used += 1
            if steps_used > s.max_tool_steps:
                content, is_error = f"Tool step limit ({s.max_tool_steps}) reached; finish now with what you have.", True
                summary = "Step limit reached"
            else:
                content, is_error, summary = await execute_tool(ctx, block.name, block.input)
            step = {"id": block.id, "tool": block.name, "summary": summary, "status": "error" if is_error else "done",
                    "input": _clip(block.input), "output": _clip(content, 1500), "at": step_at, "ms": int((time.monotonic() - step_t0) * 1000)}  # fmt: skip
            result.steps.append(step)
            await ctx.emit({"type": "step", **step})
            tool_results.append({"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error})
        messages.append({"role": "user", "content": tool_results})  # all results in ONE user turn
        if steps_used > s.max_tool_steps + 2:  # model ignored the limit message
            result.stop = "max_steps"
            break

    result.text = "".join(texts).strip()
    return result

