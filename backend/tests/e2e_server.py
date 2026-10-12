"""API server for the Playwright smoke test: real app, temp SQLite DB, scripted fake Claude (no network).

Run from backend/:  .venv/Scripts/python -m tests.e2e_server   (port 8101; user e2e@example.com / e2e-password-123)
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from typing import Any

_tmp = tempfile.mkdtemp(prefix="hq-e2e-")
os.environ.update({
    "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp}/e2e.db".replace("\\", "/"),
    "FILES_DIR": f"{_tmp}/files",
    "SESSION_SECRET": "e2e-secret-" + "x" * 40,
    "ANTHROPIC_API_KEY": "fake",
    "ALLOWED_ORIGINS": "http://localhost:3001,http://127.0.0.1:3001",
    "APP_ENV": "development",
})  # fmt: skip

import uvicorn  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.session import get_engine, sessionmaker  # noqa: E402
from app.llm import gateway  # noqa: E402
from app.models import Role  # noqa: E402
from app.services.auth import add_user  # noqa: E402
from tests.fakes import FakeAnthropic, reply, search, text, tool  # noqa: E402

EMAIL, PASSWORD = "e2e@example.com", "e2e-password-123"

HIRE = {
    "name": "Competitor Watcher",
    "title": "Competitive Intelligence Analyst",
    "role_description": "Tracks competing AI agencies in Gujarat.",
    "system_prompt": "You track competitor AI agencies in Gujarat. Each Monday report new offerings, prices and clients, with sources.",
    "model": "worker",
    "tools": ["web_search", "web_fetch"],
    "heartbeat_cron": "0 8 * * 1",
    "monthly_budget_usd": 8,
    "reason": "Nobody tracks competitors today; we keep losing deals on price.",
}


def last_user_text(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages):
        if m["role"] == "user" and isinstance(m["content"], list):
            texts = [b["text"] for b in m["content"] if isinstance(b, dict) and b.get("type") == "text"]
            if texts:
                return "\n".join(texts)
        elif m["role"] == "user" and isinstance(m["content"], str):
            return m["content"]
    return ""


class E2EClaude(FakeAnthropic):
    """Answers from the conversation instead of a fixed script."""

    def _stream(self, **kwargs: Any) -> Any:
        if not self.replies:
            self.replies.append(self.respond(kwargs))
        return super()._stream(**kwargs)

    def respond(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        msgs = kwargs["messages"]
        if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list) and msgs[-1]["content"] and \
                isinstance(msgs[-1]["content"][0], dict) and msgs[-1]["content"][0].get("type") == "tool_result":  # fmt: skip
            return reply(text("Done."))
        said = last_user_text(msgs)
        if "Title for a chat" in said:
            return reply(text("Weekly growth plan"), input_tokens=50, output_tokens=5)
        if "competitor" in said.lower():
            return reply(text("Nobody covers this today, so I'm proposing a hire."), tool("hire_agent", HIRE))
        if "price" in said.lower():
            quoted = "49999" if "49999" in said else "unknown"
            return reply(text(f"Our setup price in the attached file is **₹{quoted}**."))
        return reply(
            search("AI automation agencies Surat"),
            text(
                "Here's a quick plan:\n\n| Day | Focus |\n|---|---|\n| Mon | Textile leads |\n| Wed | Follow-ups |\n\n"
                "```python\nprint('hello from the Chief')\n```"
            ),
            web_searches=1,
        )


async def setup() -> None:
    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessionmaker()() as db:
        await add_user(db, "Founder Demo", EMAIL, PASSWORD, Role.admin)
    await get_engine().dispose()  # uvicorn runs its own event loop; start it with a fresh pool


def main() -> None:
    asyncio.run(setup())
    gateway.set_client(E2EClaude())
    from app.main import app

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8101
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
