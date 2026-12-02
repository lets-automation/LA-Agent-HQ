"""Scripted stand-in for `anthropic.AsyncAnthropic` (no network). Returns real SDK `BetaMessage` objects."""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage

_ids = itertools.count(1)


def text(t: str) -> dict[str, Any]:
    return {"type": "text", "text": t}


def tool(name: str, input: dict[str, Any], id: str | None = None) -> dict[str, Any]:  # noqa: A002
    return {"type": "tool_use", "id": id or f"toolu_{next(_ids)}", "name": name, "input": input}


def search(query: str) -> dict[str, Any]:
    return {"type": "server_tool_use", "id": f"srvtoolu_{next(_ids)}", "name": "web_search", "input": {"query": query}}


def reply(*blocks: dict[str, Any], stop: str | None = None, input_tokens: int = 1000, output_tokens: int = 200,
          web_searches: int = 0, model: str | None = None) -> dict[str, Any]:  # fmt: skip
    has_tool = any(b["type"] == "tool_use" for b in blocks)
    return {
        "content": list(blocks),
        "stop_reason": stop or ("tool_use" if has_tool else "end_turn"),
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                  "server_tool_use": {"web_search_requests": web_searches, "web_fetch_requests": 0} if web_searches else None},
        "model": model,
    }


class _Stream:
    def __init__(self, msg: BetaMessage) -> None:
        self._msg = msg

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def __aiter__(self) -> Any:
        return self._events()

    async def _events(self) -> Any:
        for block in self._msg.content:
            yield SimpleNamespace(type="content_block_start", content_block=block)
            if block.type == "text":
                for i in range(0, len(block.text), 12):
                    yield SimpleNamespace(type="text", text=block.text[i : i + 12])

    async def get_final_message(self) -> BetaMessage:
        return self._msg


Responder = Callable[[dict[str, Any]], dict[str, Any]]


def agent_of(kwargs: dict[str, Any]) -> str | None:
    """Which agent a request is for (from 'Your name: X (' in the system prompt)."""
    system = kwargs.get("system")
    joined = " ".join(b["text"] for b in system) if isinstance(system, list) else str(system or "")
    m = re.search(r"Your name: (.+?) \(", joined)
    return m.group(1) if m else None


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text")


def first_user_text(kwargs: dict[str, Any]) -> str:
    """Text of the first user turn (a plain string or text blocks: the gateway may add a cache breakpoint block)."""
    return _text_of(kwargs["messages"][0]["content"])


def last_user_text(kwargs: dict[str, Any]) -> str:
    """Text of the latest user turn ('' when it only carries tool results)."""
    content = kwargs["messages"][-1]["content"]
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text")


def is_tool_result_turn(kwargs: dict[str, Any]) -> bool:
    content = kwargs["messages"][-1]["content"]
    return isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


class FakeAnthropic:
    """`client.beta.messages.stream(**kw)`. Replies: per-agent scripts (`script_for`), then per-agent responders
    (`respond_as`), then the shared FIFO script (`script`), else "ok". Inspect `.calls`."""

    def __init__(self) -> None:
        self.replies: list[dict[str, Any]] = []
        self.agent_replies: dict[str, list[dict[str, Any]]] = {}
        self.responders: dict[str, Responder] = {}
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def script(self, *replies: dict[str, Any]) -> FakeAnthropic:
        self.replies.extend(replies)
        return self

    def script_for(self, agent: str, *replies: dict[str, Any]) -> FakeAnthropic:
        self.agent_replies.setdefault(agent, []).extend(replies)
        return self

    def respond_as(self, agent: str, responder: Responder) -> FakeAnthropic:
        self.responders[agent] = responder
        return self

    def calls_for(self, agent: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if agent_of(c) == agent]

    def _next(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        agent = agent_of(kwargs)
        if agent and self.agent_replies.get(agent):
            return self.agent_replies[agent].pop(0)
        if agent in self.responders:
            return self.responders[agent](kwargs)
        return self.replies.pop(0) if self.replies else reply(text("ok"))

    def _stream(self, **kwargs: Any) -> _Stream:
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot: the loop appends in place
        r = self._next(kwargs)
        msg = BetaMessage.model_validate({
            "id": f"msg_{next(_ids)}", "type": "message", "role": "assistant",
            "model": r["model"] or kwargs["model"], "content": r["content"],
            "stop_reason": r["stop_reason"], "stop_sequence": None, "usage": r["usage"],
        })  # fmt: skip
        return _Stream(msg)


# --- reusable agent behaviours (pytest + e2e) -------------------------------------------------------------------


def worker(deliverable_title: str) -> Any:
    """A specialist that does any task it is given: saves a deliverable, then submits it for review."""

    def respond(kw: dict[str, Any]) -> dict[str, Any]:
        if is_tool_result_turn(kw):
            return reply(text("Done: deliverable saved and task submitted for review."))
        m = re.search(r"Task #(\d+)", last_user_text(kw))
        if not m:
            return reply(text("Nothing for me."))
        tid = int(m.group(1))
        return reply(
            tool("save_deliverable", {"title": deliverable_title, "content": f"# {deliverable_title}\n\n| Company | City |\n|---|---|\n| Kiran Gems | Surat |", "task_id": tid}),
            tool("task_update", {"task_id": tid, "status": "review", "result_summary": f"{deliverable_title} is ready."}),
        )

    return respond


def chief_reviewer(kw: dict[str, Any]) -> dict[str, Any]:
    """The Chief accepts every result in its inbox, then reports to the Board with the deliverables."""
    if is_tool_result_turn(kw):
        prev = kw["messages"][-2]["content"]
        if any(getattr(b, "name", None) == "report_to_board" for b in prev):
            return reply(text("Reported."))
        return reply(tool("report_to_board", {"message": "Both tasks are done — research and outreach drafts attached.",
                                              "deliverable_ids": [1, 2]}))  # fmt: skip
    ids = sorted({int(x) for x in re.findall(r"Task #(\d+)", last_user_text(kw))})
    if not ids:
        return reply(text("Inbox reviewed."))
    return reply(*[tool("task_update", {"task_id": i, "status": "done"}) for i in ids])
