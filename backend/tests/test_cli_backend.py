"""Subscription backends (LLM_BACKEND=claude-cli / codex-cli): the CLI process is replaced by scripted output."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.llm import cli_backend, gateway
from app.llm.cli_backend import Block, parse_reply, render_conversation
from app.models import Agent, LLMUsage, Memory
from app.runtime.agent_loop import run_loop
from app.tools.base import ToolContext, tools_for


def test_parse_reply_splits_text_and_calls() -> None:
    text = (
        "Let me note that.\n<tool_call>\n```json\n"
        '{"name": "memory_write", "input": {"key": "k", "content": "c"}}\n```\n</tool_call>\n'
        '<tool_call>{"name": "memory_read", "input": {}}</tool_call>\nThe results show… (guess)'
    )
    visible, calls = parse_reply(text)
    assert visible == "Let me note that."
    assert [c.name for c in calls] == ["memory_write", "memory_read"]
    assert calls[0].input == {"key": "k", "content": "c"} and calls[0].id.startswith("toolu_cli_")


def test_parse_reply_bad_json_becomes_error_call() -> None:
    _, calls = parse_reply("<tool_call>not json</tool_call>")
    assert calls[0].name == "invalid_tool_call"
    visible, calls = parse_reply("All done, no tools needed.")
    assert visible == "All done, no tools needed." and calls == []


async def test_stream_filter_hides_tool_markup() -> None:
    shown: list[str] = []

    async def on_text(t: str) -> None:
        shown.append(t)

    f = cli_backend._StreamFilter(on_text)
    for chunk in ["Checking ", "now.\n<to", "ol_call>{\"name\": \"x\"}</tool_call> after"]:
        await f.feed(chunk)
    await f.close()
    assert "".join(shown).strip() == "Checking now."


def test_render_conversation_round_trips_tool_turns() -> None:
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA=="}},
                                     {"type": "text", "text": "hi"}]},
        {"role": "assistant", "content": [Block(type="text", text="ok"), Block(type="tool_use", id="t1", name="memory_read", input={})]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "no notes", "is_error": False}]},
    ]  # fmt: skip
    prompt, images = render_conversation(messages)
    assert len(images) == 1 and "[image #1 attached]" in prompt
    assert '<tool_call id="t1">' in prompt and '<tool_result id="t1" error="false">' in prompt
    assert '<turn role="tool_results">' in prompt


def _claude_lines(text: str) -> list[str]:
    deltas = [json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}})
              for t in (text[: len(text) // 2], text[len(text) // 2 :])]  # fmt: skip
    result = {"type": "result", "subtype": "success", "is_error": False, "result": text,
              "usage": {"input_tokens": 100, "output_tokens": 20}}  # fmt: skip
    return [*deltas, json.dumps(result)]


@pytest.fixture()
def fake_cli(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Scripted CLI: each call pops the next reply; records the args and stdin it got."""
    calls: list[dict[str, Any]] = []
    replies: list[Any] = []

    async def fake_run(args: list[str], stdin: bytes, cwd: str, on_line: Any, timeout: float) -> tuple[int, str]:
        calls.append({"args": args, "stdin": stdin.decode(), "env": cli_backend._env()})
        reply = replies.pop(0)
        if isinstance(reply, tuple):  # (exit code, stderr, lines)
            for line in reply[2]:
                await on_line(line)
            return reply[0], reply[1]
        for line in reply:
            await on_line(line)
        return 0, ""

    monkeypatch.setattr(cli_backend, "_run", fake_run)
    monkeypatch.setattr(cli_backend, "_binary", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(get_settings(), "llm_backend", "claude-cli")
    calls.append({"replies": replies})
    return calls


async def test_agent_loop_runs_tools_through_claude_cli(company: None, db: Any, fake_cli: list[dict[str, Any]],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-leak")
    replies = fake_cli.pop(0)["replies"]
    replies.append(_claude_lines('Saving it.\n<tool_call>{"name": "memory_write", "input": {"key": "Pref", "content": "Likes WhatsApp"}}</tool_call>'))
    replies.append(_claude_lines("Noted: they prefer WhatsApp."))
    agent = (await db.execute(select(Agent).where(Agent.name == "Chief"))).scalars().one()
    shown: list[str] = []

    async def emit(ev: dict[str, Any]) -> None:
        if ev["type"] == "text":
            shown.append(ev["text"])

    ctx = ToolContext(agent_id=agent.id, emit=emit)
    messages: list[dict[str, Any]] = [{"role": "user", "content": "Remember they like WhatsApp."}]
    result = await run_loop(ctx, model=agent.model, system=[{"type": "text", "text": "You are the Chief."}],
                            messages=messages, tools=tools_for(agent.tools, agent.model))  # fmt: skip

    assert result.error is None, result.error
    assert result.text.endswith("Noted: they prefer WhatsApp.")
    assert [s["tool"] for s in result.steps] == ["memory_write"] and result.steps[0]["status"] == "done"
    assert "<tool_call" not in "".join(shown)
    assert (await db.execute(select(Memory).where(Memory.key == "Pref"))).scalars().one()
    # 2nd call saw the tool result; the CLI never got the API key or our tools as built-ins
    assert "<tool_result" in fake_cli[1]["stdin"] and "must-not-leak" not in json.dumps(fake_cli[1]["env"])
    assert "ANTHROPIC_API_KEY" not in fake_cli[0]["env"]
    args = fake_cli[0]["args"]
    assert args[args.index("--tools") + 1] == ""  # native tools stay off: one tool protocol only
    system_file = next(a for a in args if a.endswith("system.md"))
    del system_file  # (temp dir is gone; the catalogue is checked in test_web_tools_are_protocol_tools)
    rows = (await db.execute(select(LLMUsage))).scalars().all()
    assert len(rows) == 2 and all(r.cost_usd == 0 and r.model.startswith("claude-cli:") for r in rows)
    assert rows[0].input_tokens == 100


async def test_cli_errors_are_plain_language(company: None, fake_cli: list[dict[str, Any]]) -> None:
    replies = fake_cli.pop(0)["replies"]
    replies.append((1, "", [json.dumps({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"})]))
    with pytest.raises(gateway.LLMError, match="isn't signed in"):
        await gateway.complete(model="claude-haiku-5-5", system="s", prompt="p", meta=gateway.CallMeta())
    replies.append((1, "Claude usage limit reached", []))
    with pytest.raises(gateway.LLMError, match="usage limit"):
        await gateway.complete(model="claude-haiku-5-5", system="s", prompt="p", meta=gateway.CallMeta())


async def test_codex_backend_maps_models_and_parses_events(company: None, fake_cli: list[dict[str, Any]],
                                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    replies = fake_cli.pop(0)["replies"]
    monkeypatch.setattr(get_settings(), "llm_backend", "codex-cli")
    monkeypatch.setattr(get_settings(), "codex_model_cheap", "gpt-mini-test")
    replies.append([
        json.dumps({"type": "thread.started", "thread_id": "x"}),
        json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Short title"}}),
        json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 3}}),
    ])
    text, usage = await gateway.complete(model="claude-haiku-5-5", system="Name this chat.", prompt="hello", meta=gateway.CallMeta())
    assert text == "Short title"
    args = fake_cli[0]["args"]
    assert args[args.index("--model") + 1] == "gpt-mini-test" and "read-only" in args
    assert "<instructions>\nName this chat." in fake_cli[0]["stdin"]
    assert usage.cost_usd == 0 and usage.model == "codex-cli:gpt-mini-test" and usage.cache_read_tokens == 10


def test_function_calls_format_is_parsed_and_hidden() -> None:
    text = ('Searching now.\n<function_calls> <invoke name="WebSearch"> <parameter name="query">site:linkedin.com Surat</parameter> '
            '<parameter name="mode">standard</parameter> </invoke> </function_calls>')
    visible, calls = parse_reply(text)
    assert visible == "Searching now." and calls[0].name == "web_search"
    assert calls[0].input == {"query": "site:linkedin.com Surat", "mode": "standard"}
    _, calls = parse_reply('<tool_call>{"name": "WebFetch", "input": {"url": "https://x.example"}}</tool_call>')
    assert calls[0].name == "web_fetch"


async def test_stream_filter_hides_function_calls_markup() -> None:
    shown: list[str] = []

    async def on_text(t: str) -> None:
        shown.append(t)

    f = cli_backend._StreamFilter(on_text)
    for chunk in ["I'll search.\n<func",'tion_calls><invoke name="WebSearch">', "</invoke></function_calls>"]:
        await f.feed(chunk)
    await f.close()
    assert "".join(shown).strip() == "I'll search."


def test_web_tools_are_protocol_tools() -> None:
    tools = [{"type": "web_search_20260209", "name": "web_search"}, {"name": "memory_read", "description": "d", "input_schema": {"type": "object"}}]
    text, web = cli_backend._tool_catalogue(tools, "claude-cli")
    assert web and "## web_search" in text and '"query"' in text and "built-in" not in text
    text, _ = cli_backend._tool_catalogue(tools, "codex-cli")
    assert "## web_search" not in text and "not available" in text


async def test_executor_runs_web_tools_via_helper_and_explains_unknown_tools(company: None, db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.runtime.executor import execute_tool
    from app.tools.base import ToolContext

    seen: list[tuple[str, dict[str, Any]]] = []

    async def fake_lookup(name: str, args: dict[str, Any]) -> str:
        seen.append((name, args))
        return "1. Surat Diamond Bourse news - https://example.com/a"

    monkeypatch.setattr(cli_backend, "web_lookup", fake_lookup)
    chief = (await db.execute(select(Agent).where(Agent.name == "Chief"))).scalars().one()
    out, is_error, summary = await execute_tool(ToolContext(agent_id=chief.id), "web_search", {"query": "Surat diamonds"})
    assert not is_error and "example.com/a" in out and summary == "Searched web: Surat diamonds"
    out, is_error, _ = await execute_tool(ToolContext(agent_id=chief.id), "WebSearchX", {})
    assert is_error and "Your tools are:" in out and "web_search" in out
    ops = (await db.execute(select(Agent).where(Agent.name == "Ops Reporter"))).scalars().one()  # has no web tools
    out, is_error, _ = await execute_tool(ToolContext(agent_id=ops.id), "web_search", {"query": "x"})
    assert is_error and "not allowed" in out and len(seen) == 1
