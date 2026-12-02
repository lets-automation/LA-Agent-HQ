"""The ONE place the app talks to Claude.

Every call: kill-switch + budget check first (refuse if the agent's or the company's monthly budget is used up),
then the model call, then a `LLMUsage` row with tokens and cost.
Engine (LLM_BACKEND): `api` = streamed Messages API with ANTHROPIC_API_KEY (explicitly passed);
`claude-cli` / `codex-cli` = the founder's own subscription through the official CLI (`llm/cli_backend.py`;
the CLI holds its login, the app never reads it; cost is logged as $0, tokens are still logged).
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import anthropic
from anthropic.types.beta import BetaMessage
from sqlalchemy import func, select

from app import obs
from app.config import env_value, get_settings, is_protected_env
from app.db import tenancy
from app.db.session import sessionmaker
from app.llm import cli_backend
from app.llm.pricing import cost_usd
from app.models import Agent, AgentStatus, Company, LLMUsage
from app.services import alerts, engines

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


_client: Any = None  # tests: a scripted fake used for every company
_clients: dict[str, Any] = {}


def api_key_for(company: Any | None) -> str:
    """The primary company uses ANTHROPIC_API_KEY; every other company its own key (`anthropic_key_env` names the
    .env variable). Client companies are never routed through our key or a subscription (spec, Phase 9)."""
    if company is not None and not tenancy.is_primary_id(company.id):
        var = str((company.settings_json or {}).get("anthropic_key_env") or "")
        if var and is_protected_env(var):  # never the founder's key or another app secret, whatever the settings say
            raise LLMError(f"{company.name} is set to use {var}, which belongs to the app itself. Give it its own key variable in Settings → Companies.")
        key = env_value(var) if var else ""
        if not key:
            raise LLMError(f"{company.name} has no Anthropic API key yet. Add it to .env as {var or 'CLIENT_NAME_ANTHROPIC_API_KEY'}, "
                           "set that name in Settings → Companies, and restart the api and worker.")  # fmt: skip
        return key
    key = get_settings().anthropic_api_key
    if not key or key.startswith("sk-ant-REPLACE"):
        raise LLMError("ANTHROPIC_API_KEY is not set. Add it to .env and restart the app.")
    return key


def get_client(company: Any | None = None) -> Any:
    """An AsyncAnthropic client for the company's own key (cached per key)."""
    if _client is not None:
        return _client
    key = api_key_for(company)
    if key not in _clients:
        _clients[key] = anthropic.AsyncAnthropic(api_key=key, max_retries=2, timeout=600)
    return _clients[key]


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


async def ensure_allowed(agent_id: int | None) -> Company | None:
    """Raise BudgetExceeded if the company/agent is paused or over budget; returns the company row."""
    async with sessionmaker()() as db:
        await tenancy.primary_id(db)  # every process must know the primary company before routing engines/keys
        company = await tenancy.current_row(db)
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
    return company


async def record_usage(model: str, usage: Any, meta: CallMeta, *, cost: float | None = None, duration_ms: int = 0) -> LLMUsage:
    """Write one ledger row for a finished call and return it (`cost` overrides the price table)."""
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
        duration_ms=max(0, int(duration_ms)),
    )
    row.cost_usd = cost if cost is not None else cost_usd(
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


async def _cli_call(backend: str, *, model: str, company: Any, system: Any, messages: list[dict[str, Any]], meta: CallMeta,
                    tools: list[dict[str, Any]] | None, on_text: TextCallback | None,
                    on_block_start: BlockCallback | None, started: float = 0.0) -> tuple[Any, LLMUsage]:  # fmt: skip
    """One call through a subscription CLI. Raises cli_backend.CLIError (with `.limited`) on failure."""
    cli_model = engines.engine_model(backend, model, company)
    try:
        msg = await cli_backend.stream(backend=backend, model=cli_model, system=system, messages=messages, tools=tools,
                                       on_text=on_text, on_block_start=on_block_start)  # fmt: skip
    except cli_backend.CLIError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("CLI call crashed (%s)", backend)
        raise LLMError("The subscription CLI call failed unexpectedly. Please try again.") from exc
    usage = await record_usage(f"{backend}:{msg.model}", msg.usage, meta, cost=0.0, duration_ms=int((time.monotonic() - started) * 1000) if started else 0)
    return msg, usage


def with_history_cache(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A copy of `messages` with a cache breakpoint on the last user turn, so the conversation so far (and every earlier
    tool step) is read from the prompt cache on the next call instead of billed in full again. The caller's list is
    never changed. Turns too short to cache are simply not cached by the API (no error)."""
    if not messages or messages[-1].get("role") != "user":
        return messages
    last = messages[-1]
    content = last.get("content")
    if isinstance(content, str):
        blocks: list[Any] = [{"type": "text", "text": content}]
    elif isinstance(content, list) and content and isinstance(content[-1], dict):
        blocks = list(content)
    else:
        return messages
    blocks[-1] = {**blocks[-1], "cache_control": {"type": "ephemeral"}}
    return [*messages[:-1], {**last, "content": blocks}]


async def _api_call(*, company: Any = None, model: str, system: Any, messages: list[dict[str, Any]], meta: CallMeta, tools: list[dict[str, Any]] | None,
                    max_tokens: int | None, effort: str | None, on_text: TextCallback | None,
                    on_block_start: BlockCallback | None, started: float = 0.0) -> tuple[BetaMessage, LLMUsage]:  # fmt: skip
    s = get_settings()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens or s.llm_max_tokens,
        "system": system,
        "messages": with_history_cache(messages),
        "thinking": {"type": "adaptive"},  # reasoning stays hidden (display defaults to "omitted")
        "output_config": {"effort": effort or s.llm_effort},
    }
    if tools:
        kwargs["tools"] = tools
    if model in FALLBACK_MODELS:
        kwargs["fallbacks"] = "default"
        kwargs["betas"] = [FALLBACK_BETA]
    client = get_client(company)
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
    usage = await record_usage(final.model or model, final.usage, meta, duration_ms=int((time.monotonic() - started) * 1000) if started else 0)
    if usage.cost_usd > 0:
        await alerts.check_budgets(meta.agent_id)
    return final, usage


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
    """One model call (after the budget check), on the engine the plan-limit guard picks. Returns the final
    message and its usage row."""
    started = time.monotonic()
    with obs.span(f"chat {model}", **{"gen_ai.operation.name": "chat", "gen_ai.request.model": model, "la.purpose": meta.purpose,
                                      "la.agent_id": meta.agent_id, "la.run_id": meta.run_id}) as sp:  # fmt: skip
        try:
            result = await _stream(model=model, system=system, messages=messages, meta=meta, tools=tools, max_tokens=max_tokens, effort=effort,
                                   on_text=on_text, on_block_start=on_block_start, started=started)  # fmt: skip
        except LLMError as exc:
            obs.mark_error(sp, str(exc))
            raise
        usage = result[1]
        obs.set_attrs(sp, **{"gen_ai.system": "anthropic" if ":" not in usage.model else usage.model.split(":", 1)[0],
                             "gen_ai.response.model": usage.model, "gen_ai.usage.input_tokens": usage.input_tokens,
                             "gen_ai.usage.output_tokens": usage.output_tokens, "la.cost_usd": usage.cost_usd})  # fmt: skip
        return result


async def _stream(*, model: str, system: Any, messages: list[dict[str, Any]], meta: CallMeta, tools: list[dict[str, Any]] | None,
                  max_tokens: int | None, effort: str | None, on_text: TextCallback | None, on_block_start: BlockCallback | None,
                  started: float) -> tuple[BetaMessage, LLMUsage]:  # fmt: skip
    company = await ensure_allowed(meta.agent_id)
    route = await engines.route(company)
    if route["limited"]:
        await engines.plan_alerts(route)
        raise BudgetExceeded(engines.limit_message(route))
    backend = route["engine"]
    call = {"model": model, "system": system, "messages": messages, "meta": meta, "tools": tools,
            "on_text": on_text, "on_block_start": on_block_start, "started": started}  # fmt: skip
    for attempt in (1, 2):
        if backend not in engines.CLI_ENGINES:
            result = await _api_call(company=company, max_tokens=max_tokens, effort=effort, **call)
            break
        try:
            result = await _cli_call(backend, company=company, **call)
            break
        except cli_backend.CLIError as exc:
            log.warning("CLI call failed (%s): %s", backend, exc)
            if not exc.limited or attempt == 2:
                raise LLMError(str(exc)) from exc
            engines.mark_limited(backend)  # the plan ran out mid-run: try the fallback once
            retry = await engines.route(company)
            if retry["limited"] or retry["engine"] == backend:
                await engines.plan_alerts(retry)
                raise LLMError(str(exc)) from exc
            backend = retry["engine"]
    with contextlib.suppress(Exception):  # alerts never break a call
        await engines.plan_alerts(await engines.route(company))
    return result  # type: ignore[return-value]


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
