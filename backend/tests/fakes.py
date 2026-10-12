"""Scripted stand-in for `anthropic.AsyncAnthropic` (no network). Returns real SDK `BetaMessage` objects."""

from __future__ import annotations

import itertools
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
                  "server_tool_use": {"web_search_requests": web_searches, "web_fetch_requests": 0} if web_searches else None},  # fmt: skip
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


class FakeAnthropic:
    """`client.beta.messages.stream(**kw)`; queue replies with `.script(...)`; inspect `.calls`."""

    def __init__(self) -> None:
        self.replies: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def script(self, *replies: dict[str, Any]) -> FakeAnthropic:
        self.replies.extend(replies)
        return self

    def _stream(self, **kwargs: Any) -> _Stream:
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot: the loop appends in place
        r = self.replies.pop(0) if self.replies else reply(text("ok"))
        msg = BetaMessage.model_validate({
            "id": f"msg_{next(_ids)}", "type": "message", "role": "assistant",
            "model": r["model"] or kwargs["model"], "content": r["content"],
            "stop_reason": r["stop_reason"], "stop_sequence": None, "usage": r["usage"],
        })  # fmt: skip
        return _Stream(msg)
