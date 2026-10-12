"""The ONE place the app talks to Claude.

Every call: kill-switch + budget check first (refuse if the agent's or the company's monthly budget is used up),
then a streamed Messages API call, then a `LLMUsage` row with tokens and cost.
Access is via `ANTHROPIC_API_KEY` only (explicitly passed; never ambient Claude.ai / Claude Code credentials).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import anthropic
from anthropic.types.beta import BetaMessage
from sqlalchemy import func, select

from app.config import get_settings
from app.db.session import sessionmaker
from app.llm.pricing import cost_usd
from app.models import Agent, AgentStatus, Company, LLMUsage

log = logging.getLogger(__name__)

# Models that accept server-side refusal fallbacks (`fallbacks: "default"`).
FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1")
FALLBACK_BETA = "server-side-fallback-2026-07-01"

TextCallback = Callable[[str], Awaitable[None]]
BlockCallback = Callable[[Any], Awaitable[None]]


class LLMError(Exception):
    """A model call could not be made or failed. `str(err)` is a plain-language message for the UI."""


class BudgetExceeded(LLMError):
    """Refused because a monthly budget is used up (or the company/agent is paused)."""


@dataclass
class CallMeta:
    """Who/what a call is for (goes into the usage ledger)."""

    agent_id: int | None = None
    task_id: int | None = None
    run_id: int | None = None
    conversation_id: int | None = None
    purpose: str = "chat"


_client: Any = None


def get_client() -> Any:
    """Process-wide AsyncAnthropic client built from ANTHROPIC_API_KEY."""
    global _client
    if _client is None:
        key = get_settings().anthropic_api_key
        if not key or key.startswith("sk-ant-REPLACE"):
            raise LLMError("ANTHROPIC_API_KEY is not set. Add it to .env and restart the app.")
        _client = anthropic.AsyncAnthropic(api_key=key, max_retries=2, timeout=600)
    return _client


def set_client(client: Any) -> None:
    """Swap the client (tests use a scripted fake)."""
    global _client
    _client = client


def month_start() -> datetime:
    """Start of the current month in the company's timezone (budgets reset monthly)."""
    now = datetime.now(ZoneInfo(get_settings().timezone))
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def spent_this_month(agent_id: int | None = None) -> float:
    """USD spent this month, company-wide or for one agent."""
    async with sessionmaker()() as db:
        since = month_start().astimezone(timezone.utc)  # UTC bounds: SQLite stores naive UTC wall-clock
        q = select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)).where(LLMUsage.created_at >= since)
        if agent_id is not None:
            q = q.where(LLMUsage.agent_id == agent_id)
        return float((await db.execute(q)).scalar_one())


async def ensure_allowed(agent_id: int | None) -> None:
    """Raise BudgetExceeded if the company/agent is paused or over budget."""
    async with sessionmaker()() as db:
        company = (await db.execute(select(Company))).scalars().first()
        agent = await db.get(Agent, agent_id) if agent_id else None
    if company and company.paused:
        raise BudgetExceeded("The company is paused (kill switch). Resume it in Settings to continue.")
    if agent and agent.status != AgentStatus.active:
        raise BudgetExceeded(f"{agent.name} is {agent.status.value}. Resume the agent to continue.")
    limit = company.monthly_budget_usd if company else get_settings().monthly_budget_usd
    spent = await spent_this_month()
    if spent >= limit:
        raise BudgetExceeded(
            f"This month's AI budget (${limit:.2f}) is used up (${spent:.2f} spent). Raise it in Settings to continue."
        )
    if agent and agent.monthly_budget_usd > 0:
        agent_spent = await spent_this_month(agent.id)
        if agent_spent >= agent.monthly_budget_usd:
            raise BudgetExceeded(
                f"{agent.name}'s monthly budget (${agent.monthly_budget_usd:.2f}) is used up. "
                "Raise it on the agent's profile to continue."
            )


async def record_usage(model: str, usage: Any, meta: CallMeta) -> LLMUsage:
    """Write one ledger row for a finished call and return it."""
    server = getattr(usage, "server_tool_use", None)
    row = LLMUsage(
        agent_id=meta.agent_id,
        task_id=meta.task_id,
        run_id=meta.run_id,
        conversation_id=meta.conversation_id,
        purpose=meta.purpose,
        model=model,
        input_tokens=getattr(usage, "input_tokens", 0) or 0,
        output_tokens=getattr(usage, "output_tokens", 0) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        web_searches=(getattr(server, "web_search_requests", 0) or 0) if server else 0,
    )
    row.cost_usd = cost_usd(
        model,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        cache_write_tokens=row.cache_write_tokens,
        cache_read_tokens=row.cache_read_tokens,
        web_searches=row.web_searches,
    )
    async with sessionmaker()() as db:
        db.add(row)
        await db.commit()
    log.info("llm call agent=%s purpose=%s model=%s in=%s out=%s cost=$%.4f",
             meta.agent_id, meta.purpose, model, row.input_tokens, row.output_tokens, row.cost_usd)  # fmt: skip
    return row


def _api_message(exc: anthropic.APIStatusError) -> str:
    """The human message inside an API error body (not the raw 'Error code: 400 - {...}' dump)."""
    body = exc.body if isinstance(exc.body, dict) else {}
    err = body.get("error") if isinstance(body.get("error"), dict) else body
    return str(err.get("message") or exc.message)


def _plain_error(exc: Exception) -> LLMError:
    if isinstance(exc, anthropic.APIStatusError) and "credit balance" in _api_message(exc).lower():
        return LLMError(
            "Your Anthropic account is out of API credits. Add credits at console.anthropic.com → Settings → Billing, "
            "then try again (no restart needed)."
        )
    if isinstance(exc, anthropic.AuthenticationError):
        return LLMError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY in .env.")
    if isinstance(exc, anthropic.PermissionDeniedError):
        return LLMError("The Anthropic API key isn't allowed to use this model.")
    if isinstance(exc, anthropic.RateLimitError):
        return LLMError("Claude is rate-limiting us right now. Wait a minute and try again.")
    if isinstance(exc, anthropic.BadRequestError):
        return LLMError(f"Claude rejected the request: {_api_message(exc)}")
    if isinstance(exc, anthropic.APIStatusError):
        return LLMError("Claude is having trouble right now. Please try again in a moment.")
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMError("Can't reach Claude. Check the server's internet connection.")
    return LLMError("The AI call failed unexpectedly. Please try again.")


async def stream(
    *,
    model: str,
    system: list[dict[str, Any]] | str,
    messages: list[dict[str, Any]],
    meta: CallMeta,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int | None = None,
    effort: str | None = None,
    on_text: TextCallback | None = None,
    on_block_start: BlockCallback | None = None,
) -> tuple[BetaMessage, LLMUsage]:
    """One streamed model call (after the budget check). Returns the final message and its usage row."""
    await ensure_allowed(meta.agent_id)
    s = get_settings()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens or s.llm_max_tokens,
        "system": system,
        "messages": messages,
        "thinking": {"type": "adaptive"},  # reasoning stays hidden (display defaults to "omitted")
        "output_config": {"effort": effort or s.llm_effort},
    }
    if tools:
        kwargs["tools"] = tools
    if model in FALLBACK_MODELS:
        kwargs["fallbacks"] = "default"
        kwargs["betas"] = [FALLBACK_BETA]
    client = get_client()
    try:
        async with client.beta.messages.stream(**kwargs) as st:
            async for event in st:
                if event.type == "text" and on_text is not None:
                    await on_text(event.text)
                elif event.type == "content_block_start" and on_block_start is not None:
                    await on_block_start(event.content_block)
            final: BetaMessage = await st.get_final_message()
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001 — mapped to a plain-language message
        log.warning("LLM call failed (%s): %s", type(exc).__name__, exc)
        raise _plain_error(exc) from exc
    usage = await record_usage(final.model or model, final.usage, meta)
    return final, usage


async def complete(
    *, model: str, system: str, prompt: str, meta: CallMeta, max_tokens: int = 1000, effort: str = "low"
) -> tuple[str, LLMUsage]:
    """Small one-shot call (titles, summaries). Returns (text, usage)."""
    final, usage = await stream(
        model=model,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        meta=meta,
        max_tokens=max_tokens,
        effort=effort,
    )
    text = "".join(b.text for b in final.content if b.type == "text")
    return text.strip(), usage
