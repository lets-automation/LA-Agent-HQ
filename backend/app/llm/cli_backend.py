"""Subscription backends: run each model call through an official CLI the founder signed in to.

LLM_BACKEND=claude-cli -> `claude -p` (Claude Code, Claude Pro/Max login)
LLM_BACKEND=codex-cli  -> `codex exec` (OpenAI Codex, ChatGPT login)

The app never reads, stores or forwards the login: the CLI keeps its own credentials (CLAUDE_CONFIG_DIR /
CODEX_HOME, a Docker volume) and gets a minimal environment, so ANTHROPIC_API_KEY / OPENAI_API_KEY and the
app's own secrets never reach it. Its built-in coding tools are switched off (Claude) or sandboxed read-only in
an empty folder (Codex).

Our tools keep running in our own agent loop: each call renders the system prompt, the tool catalogue and the
conversation as text, the model answers with plain text plus `<tool_call>` blocks, and this module turns that
back into the same message shape the Messages API returns (text / tool_use blocks, stop_reason, usage). So
`runtime/agent_loop.py`, the executor and the Board-approval gate work unchanged.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)

BACKENDS = ("api", "claude-cli", "codex-cli")
TOOL_OPEN, TOOL_CLOSE = "<tool_call>", "</tool_call>"
_TOOL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)
# Another call format models fall back to; parsed the same way and never shown to the user.
_OPENERS = (TOOL_OPEN, "<function_calls", "<invoke ")
_INVOKE_RE = re.compile(r'<invoke\s+name="([^"]+)"\s*>(.*?)</invoke>', re.DOTALL)
_PARAM_RE = re.compile(r'<parameter\s+name="([^"]+)"\s*>(.*?)</parameter>', re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")
# Claude Code's own web tools -> the names the rest of the app uses for Anthropic's server tools.
_WEB_TOOLS = {"WebSearch": "web_search", "WebFetch": "web_fetch"}
# Only these variables reach the CLI (no API keys, no app secrets).
_ENV_KEEP = (
    "PATH", "HOME", "USER", "LANG", "LC_ALL", "TZ", "TMPDIR", "TEMP", "TMP", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "XDG_CACHE_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy",
    "http_proxy", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
    # Windows (dev machine)
    "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "HOMEDRIVE",
    "HOMEPATH", "PROGRAMDATA", "PROGRAMFILES",
)  # fmt: skip

PROTOCOL = """\
# Tools
You can use the company's tools listed below. To call a tool, write a block exactly like this:

<tool_call>
{"name": "tool_name", "input": {"field": "value"}}
</tool_call>

Rules:
- The block must contain one JSON object with "name" and "input" (matching the tool's input schema).
- You may write several tool_call blocks in one message when the calls don't depend on each other.
- After your tool_call block(s), STOP. The results arrive in the next turn inside <tool_result> tags. Never write
  tool results yourself and never pretend a tool ran.
- Text you write before the tool calls is shown to the person live, so keep it to a short note of what you're doing.
- When you have everything you need, write your final answer with no tool_call block.
- Only the tools listed here exist. Do not try to run shell commands, read files or edit code.
"""

_semaphore: asyncio.Semaphore | None = None


class CLIError(Exception):
    """A CLI call failed; `str()` is a plain-language message for the UI. `limited` = plan usage limit hit."""

    def __init__(self, message: str, *, limited: bool = False) -> None:
        super().__init__(message)
        self.limited = limited


@dataclass
class Block:
    """Mimics an Anthropic content block (attribute access, like the SDK objects the loop expects)."""

    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: Any = None


@dataclass
class CLIMessage:
    """Mimics `BetaMessage` for the agent loop."""

    content: list[Block]
    model: str
    stop_reason: str = "end_turn"
    usage: Any = field(default_factory=lambda: SimpleNamespace(input_tokens=0, output_tokens=0))


# --------------------------------------------------------------------------------------------- rendering


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _system_text(system: list[dict[str, Any]] | str) -> str:
    if isinstance(system, str):
        return system
    return "\n\n".join(str(_get(b, "text", "")) for b in system if _get(b, "text"))


WEB_TOOLS = {
    "web_search": ("Search the public web. Returns the most relevant results with title, URL and a short summary.",
                   {"type": "object", "properties": {"query": {"type": "string", "description": "What to search for"}},
                    "required": ["query"]}),
    "web_fetch": ("Read one public web page and return its main content (or the answer to your question about it).",
                  {"type": "object", "properties": {"url": {"type": "string"},
                                                    "question": {"type": "string", "description": "Optional: what you need from the page"}},
                   "required": ["url"]}),
}  # fmt: skip
# Names models sometimes use for the same tools.
NAME_ALIASES = {"WebSearch": "web_search", "WebFetch": "web_fetch", "websearch": "web_search", "webfetch": "web_fetch"}


def _tool_catalogue(tools: list[dict[str, Any]] | None, backend: str) -> tuple[str, bool]:
    """(catalogue text, web tools offered). Anthropic server tools (web_search/web_fetch) become ordinary protocol
    tools here; the app runs them with a helper Claude Code call (`web_lookup`)."""
    lines: list[str] = []
    web = False
    for t in tools or []:
        name = str(t.get("name"))
        if "input_schema" in t:
            schema = json.dumps(t["input_schema"], ensure_ascii=False, separators=(",", ":"))
            lines.append(f"## {name}\n{t.get('description', '').strip()}\nInput schema: {schema}")
        elif name in WEB_TOOLS:
            web = True
            if backend == "claude-cli":
                desc, schema = WEB_TOOLS[name]
                lines.append(f"## {name}\n{desc}\nInput schema: {json.dumps(schema, separators=(',', ':'))}")
    text = PROTOCOL + "\n" + ("\n\n".join(lines) if lines else "(No company tools are available in this run.)")
    if web and backend != "claude-cli":
        text += "\n\nWeb search is not available in this setup; say so if a task needs fresh web data."
    return text, web


def _render_content(content: Any, images: list[dict[str, Any]]) -> str:
    """One turn's content as text. Image blocks are collected separately (sent as real images)."""
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for b in content or []:
        kind = _get(b, "type")
        if kind == "text":
            parts.append(str(_get(b, "text", "")))
        elif kind == "image":
            images.append(b if isinstance(b, dict) else {"type": "image", "source": _get(b, "source")})
            parts.append(f"[image #{len(images)} attached]")
        elif kind == "document":
            parts.append("[a PDF document was attached; its extracted text is included above when available]")
        elif kind == "tool_use":
            call = {"name": _get(b, "name"), "input": _get(b, "input") or {}}
            parts.append(f'<tool_call id="{_get(b, "id")}">\n{json.dumps(call, ensure_ascii=False)}\n{TOOL_CLOSE}')
        elif kind == "tool_result":
            body = _get(b, "content", "")
            if not isinstance(body, str):
                body = "\n".join(str(_get(x, "text", "")) for x in body or [])
            err = "true" if _get(b, "is_error") else "false"
            parts.append(f'<tool_result id="{_get(b, "tool_use_id")}" error="{err}">\n{body}\n</tool_result>')
        elif kind == "server_tool_use":
            inp = _get(b, "input") or {}
            parts.append(f"[used {_get(b, 'name')}: {inp.get('query') or inp.get('url') or ''}]")
    return "\n\n".join(p for p in parts if p)


def render_conversation(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The whole conversation as one prompt (each CLI call is stateless) + the images in it."""
    images: list[dict[str, Any]] = []
    turns: list[str] = []
    for m in messages:
        role = _get(m, "role")
        content = _get(m, "content")
        is_results = isinstance(content, list) and content and all(_get(b, "type") == "tool_result" for b in content)
        tag = "tool_results" if is_results else ("assistant" if role == "assistant" else "user")
        turns.append(f"<turn role=\"{tag}\">\n{_render_content(content, images)}\n</turn>")
    prompt = (
        "<conversation>\n" + "\n\n".join(turns) + "\n</conversation>\n\n"
        "Write the assistant's next message now (final answer, or a short note followed by tool_call blocks). "
        "Do not repeat the conversation or wrap your reply in <turn> tags."
    )
    return prompt, images


# --------------------------------------------------------------------------------------------- parsing


def _parse_call(raw: str) -> tuple[str, Any]:
    body = _FENCE_RE.sub("", raw.strip())
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        start, end = body.find("{"), body.rfind("}")
        try:
            data = json.loads(body[start : end + 1]) if 0 <= start < end else None
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        return "invalid_tool_call", {"error": "tool_call must be a JSON object with 'name' and 'input'", "raw": raw[:500]}
    inp = data.get("input", data.get("arguments", {}))
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except json.JSONDecodeError:
            pass
    return data["name"], inp if isinstance(inp, dict) else {}


def _first_opener(text: str) -> int:
    found = [i for i in (text.find(o) for o in _OPENERS) if i >= 0]
    return min(found) if found else -1


def _param_value(raw: str) -> Any:
    raw = raw.strip()
    try:
        return json.loads(raw) if raw[:1] in "[{" or raw in ("true", "false", "null") or re.fullmatch(r"-?\d+(\.\d+)?", raw) else raw
    except json.JSONDecodeError:
        return raw


def parse_reply(text: str) -> tuple[str, list[Block]]:
    """(text shown to the user, tool_use blocks). Text after the first tool call is dropped (it can only be a
    guess at results the model hasn't seen yet)."""
    first = _first_opener(text)
    visible = text if first < 0 else text[:first]
    calls = []
    for raw in _TOOL_RE.findall(text):
        name, inp = _parse_call(raw)
        calls.append(Block(type="tool_use", id=f"toolu_cli_{uuid.uuid4().hex[:20]}", name=NAME_ALIASES.get(name, name), input=inp))
    for name, body in _INVOKE_RE.findall(text):
        inp = {k: _param_value(v) for k, v in _PARAM_RE.findall(body)}
        calls.append(Block(type="tool_use", id=f"toolu_cli_{uuid.uuid4().hex[:20]}", name=NAME_ALIASES.get(name, name), input=inp))
    if first >= 0 and not calls and text.startswith(TOOL_OPEN, first):  # opened but never closed: try to salvage it
        name, inp = _parse_call(text[first + len(TOOL_OPEN) :])
        calls.append(Block(type="tool_use", id=f"toolu_cli_{uuid.uuid4().hex[:20]}", name=name, input=inp))
    return visible.strip(), calls


class _StreamFilter:
    """Relays text deltas live but never shows tool_call markup (or anything after it)."""

    def __init__(self, on_text: Any) -> None:
        self.on_text, self.buf, self.stopped = on_text, "", False

    async def feed(self, delta: str) -> None:
        if self.stopped or self.on_text is None:
            return
        self.buf += delta
        i = _first_opener(self.buf)
        if i >= 0:
            self.stopped = True
            if self.buf[:i].rstrip():
                await self.on_text(self.buf[:i].rstrip())
            return
        longest = max(len(o) for o in _OPENERS) - 1
        keep = next((n for n in range(min(longest, len(self.buf)), 0, -1) if any(o.startswith(self.buf[-n:]) for o in _OPENERS)), 0)
        out, self.buf = self.buf[: len(self.buf) - keep], self.buf[len(self.buf) - keep :]
        if out:
            await self.on_text(out)

    async def close(self) -> None:
        if not self.stopped and self.buf and self.on_text is not None:
            await self.on_text(self.buf)
        self.buf = ""


# --------------------------------------------------------------------------------------------- process


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _ENV_KEEP}
    env["DISABLE_AUTOUPDATER"] = "1"
    env["CODEX_DISABLE_UPDATE_CHECK"] = "1"
    return env


def _binary(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise CLIError(
            f"The `{name}` command isn't installed on the server. Rebuild the backend image (docker compose build) "
            "or set the CLI path in .env."
        )
    return path


def _sem() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(max(1, get_settings().cli_max_concurrent))
    return _semaphore


def _friendly(backend: str, text: str) -> CLIError:
    low = text.lower()
    who = "Claude Code" if backend == "claude-cli" else "Codex"
    login = (
        "docker compose exec -it api env -u ANTHROPIC_API_KEY claude auth login"
        if backend == "claude-cli"
        else "docker compose exec -it api codex login --device-auth"
    )
    if any(k in low for k in ("not logged in", "/login", "please log in", "login required", "unauthorized", "401",
                              "invalid api key", "authentication", "sign in")):  # fmt: skip
        return CLIError(f"The {who} CLI isn't signed in to your subscription. Run `{login}` once, then try again.")
    if any(k in low for k in ("usage limit", "rate limit", "limit reached", "429", "quota", "too many requests")):
        return CLIError(f"Your {who} subscription's usage limit is reached for now. Try again after it resets.", limited=True)
    # The CLI prints harmless "[claude-code:...]" notices on stderr; report the real last error line instead.
    lines = [ln for ln in text.strip().splitlines() if ln.strip() and not ln.lstrip().startswith("[claude-code:")]
    tail = lines[-1][:300] if lines else "no output"
    return CLIError(f"The {who} CLI call failed: {tail}")


async def _run(args: list[str], stdin: bytes, cwd: str, on_line: Any, timeout: float) -> tuple[int, str]:
    """Run a CLI, feed stdin, hand each stdout line to `on_line`; returns (exit code, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=cwd, env=_env(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, limit=64 * 1024 * 1024,
    )  # fmt: skip
    assert proc.stdin and proc.stdout and proc.stderr
    err_chunks: list[bytes] = []

    async def pump() -> None:
        proc.stdin.write(stdin)
        await proc.stdin.drain()
        proc.stdin.close()
        while line := await proc.stdout.readline():
            await on_line(line.decode("utf-8", "replace").strip())

    async def drain_err() -> None:
        while chunk := await proc.stderr.read(65536):
            err_chunks.append(chunk)

    try:
        await asyncio.wait_for(asyncio.gather(pump(), drain_err(), proc.wait()), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, b"".join(err_chunks).decode("utf-8", "replace")[-4000:]


def _usage(data: dict[str, Any] | None, web_searches: int = 0) -> Any:
    d = data or {}
    return SimpleNamespace(
        input_tokens=int(d.get("input_tokens") or 0),
        output_tokens=int(d.get("output_tokens") or 0),
        cache_read_input_tokens=int(d.get("cache_read_input_tokens") or d.get("cached_input_tokens") or 0),
        cache_creation_input_tokens=int(d.get("cache_creation_input_tokens") or d.get("cache_write_input_tokens") or 0),
        server_tool_use=SimpleNamespace(web_search_requests=web_searches),
    )


async def _claude(model: str, system: str, prompt: str, images: list[dict[str, Any]], web: bool, workdir: str,
                  on_text: Any, on_block_start: Any) -> CLIMessage:  # fmt: skip
    s = get_settings()
    sys_file = Path(workdir) / "system.md"
    sys_file.write_text(system, encoding="utf-8")
    args = [
        _binary(s.claude_cli_path), "-p", "--input-format", "stream-json", "--output-format", "stream-json",
        "--verbose", "--include-partial-messages", "--no-session-persistence", "--setting-sources", "",
        "--strict-mcp-config", "--system-prompt-file", str(sys_file), "--tools", "WebSearch,WebFetch" if web else "",
    ]  # fmt: skip
    if model:
        args += ["--model", model]
    if web:
        args += ["--allowedTools", "WebSearch", "WebFetch"]
    content = [{"type": "image", "source": _get(img, "source")} for img in images] + [{"type": "text", "text": prompt}]
    stdin = (json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n").encode()

    filt = _StreamFilter(on_text)
    deltas: list[str] = []
    web_blocks: list[Block] = []
    result: dict[str, Any] = {}
    state = {"break": False}  # text after a web lookup starts a new paragraph

    async def on_line(line: str) -> None:
        if not line.startswith("{"):
            return
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = ev.get("type")
        if kind == "stream_event":
            inner = ev.get("event") or {}
            delta = inner.get("delta") or {}
            if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                text = delta.get("text", "")
                if state["break"]:
                    text, state["break"] = "\n\n" + text, False
                deltas.append(text)
                await filt.feed(text)
        elif kind == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "tool_use" and b.get("name") in _WEB_TOOLS:
                    blk = Block(type="server_tool_use", id=b.get("id", ""), name=_WEB_TOOLS[b["name"]], input=b.get("input") or {})
                    web_blocks.append(blk)
                    state["break"] = bool(deltas)
                    if on_block_start is not None:
                        await on_block_start(blk)
        elif kind == "rate_limit_event" and isinstance(ev.get("rate_limit_info"), dict):
            limits.update(ev["rate_limit_info"])
        elif kind == "result":
            result.update(ev)

    limits: dict[str, Any] = {}
    try:
        code, stderr = await _run(args, stdin, workdir, on_line, s.max_run_minutes * 60)
    finally:
        if limits:
            from app.services import engines  # plan usage for Settings → AI engine

            engines.save_limits("claude-cli", engines.claude_limits_from_event(limits))
    if result.get("is_error") or (code != 0 and not result):
        raise _friendly("claude-cli", f"{result.get('result') or ''}\n{stderr}")
    await filt.close()
    full = "".join(deltas) or str(result.get("result") or "")
    usage = result.get("usage") or {}
    searches = int(((usage.get("server_tool_use") or {}).get("web_search_requests")) or 0)
    return _message(full, model or "default", _usage(usage, searches), web_blocks)


async def _codex(model: str, system: str, prompt: str, images: list[dict[str, Any]], workdir: str,
                 on_text: Any) -> CLIMessage:  # fmt: skip
    s = get_settings()
    args = [_binary(s.codex_cli_path), "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
            "--ignore-rules", "--sandbox", "read-only", "--color", "never", "--cd", workdir]  # fmt: skip
    codex_model = model
    if codex_model:
        args += ["--model", codex_model]
    effort = {"max": "xhigh"}.get(s.llm_effort, s.llm_effort)
    args += ["-c", f'model_reasoning_effort="{effort}"']
    for i, img in enumerate(images):
        src = _get(img, "source") or {}
        if _get(src, "type") == "base64":
            ext = str(_get(src, "media_type", "image/png")).split("/")[-1].replace("jpeg", "jpg")
            path = Path(workdir) / f"image{i + 1}.{ext}"
            path.write_bytes(base64.b64decode(_get(src, "data", "")))
            args += ["--image", str(path)]
    args.append("-")
    stdin = (f"<instructions>\n{system}\n</instructions>\n\n{prompt}\n").encode()

    messages: list[str] = []
    usage: dict[str, Any] = {}
    failure: list[str] = []

    async def on_line(line: str) -> None:
        if not line.startswith("{"):
            return
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = ev.get("type")
        item = ev.get("item") or {}
        if kind == "item.completed" and item.get("type") == "agent_message":
            messages.append(str(item.get("text") or ""))
        elif kind == "turn.completed":
            usage.update(ev.get("usage") or {})
        elif kind in ("turn.failed", "error"):
            failure.append(json.dumps(ev.get("error") or ev.get("message") or ev)[:500])

    code, stderr = await _run(args, stdin, workdir, on_line, s.max_run_minutes * 60)
    if failure or (code != 0 and not messages):
        raise _friendly("codex-cli", "\n".join(failure) + "\n" + stderr)
    full = "\n\n".join(m for m in messages if m)
    filt = _StreamFilter(on_text)  # Codex delivers whole messages; relay the visible part once
    await filt.feed(full)
    await filt.close()
    return _message(full, codex_model or "codex-default", _usage(usage))


def _message(full: str, model: str, usage: Any, web_blocks: list[Block] | None = None) -> CLIMessage:
    visible, calls = parse_reply(full)
    content: list[Block] = list(web_blocks or [])
    if visible:
        content.append(Block(type="text", text=visible))
    content += calls
    return CLIMessage(content=content, model=model, stop_reason="tool_use" if calls else "end_turn", usage=usage)


WEB_HELPER_SYSTEM = (
    "You are a research helper. Use your WebSearch / WebFetch tools to answer, then reply with facts only: no "
    "opinions, no follow-up questions. Always include the source URLs. Never invent results."
)


async def web_lookup(name: str, args: dict[str, Any]) -> str:
    """Run web_search / web_fetch for an agent on a subscription engine: one small Claude Code call with its
    built-in web tools (cheapest model). Raises CLIError."""
    s = get_settings()
    if name == "web_search":
        query = str(args.get("query") or args.get("q") or "").strip()
        if not query:
            raise CLIError("web_search needs a query.")
        prompt = (f"Search the web for: {query}\n\nReturn the 5-8 most relevant results as a numbered list: title, URL, "
                  "and one line with the key facts (include dates when shown).")  # fmt: skip
    else:
        url = str(args.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise CLIError("web_fetch needs a full http(s) URL.")
        need = str(args.get("question") or "").strip() or "the main content, summarised faithfully (keep names, numbers, dates)"
        prompt = f"Fetch {url} and return {need}. Start with the page title and URL."
    async with _sem():
        with tempfile.TemporaryDirectory(prefix="hq-web-") as workdir:
            msg = await _claude(s.web_helper_model, WEB_HELPER_SYSTEM, prompt, [], True, workdir, None, None)
    text = "\n".join(b.text for b in msg.content if b.type == "text").strip()
    return text[:15_000] or "(no results)"


async def stream(*, backend: str, model: str, system: list[dict[str, Any]] | str, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]] | None, on_text: Any, on_block_start: Any) -> CLIMessage:  # fmt: skip
    """One model call through the chosen CLI, returned in Messages-API shape. `model` is the id for that CLI
    ('' = its default); the gateway maps agents' stored models via `services.engines.engine_model`."""
    catalogue, _web = _tool_catalogue(tools, backend)
    web = False  # native tools stay off: web_search/web_fetch go through the protocol (see web_lookup)
    system_text = _system_text(system) + "\n\n" + catalogue if tools else _system_text(system)
    prompt, images = render_conversation(messages)
    async with _sem():
        with tempfile.TemporaryDirectory(prefix="hq-cli-") as workdir:
            if backend == "claude-cli":
                return await _claude(model, system_text, prompt, images, web, workdir, on_text, on_block_start)
            return await _codex(model, system_text, prompt, images, workdir, on_text)
