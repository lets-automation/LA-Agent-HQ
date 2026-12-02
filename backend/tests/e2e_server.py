"""API server for the Playwright smoke test: real app, temp SQLite DB, scripted fake Claude (no network).

Run from backend/:  .venv/Scripts/python -m tests.e2e_server   (port 8101; user e2e@example.com / e2e-password-123)
"""

from __future__ import annotations

import asyncio
import os
import re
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
    "SCHEDULER_ENABLED": "false",
    "EMBEDDINGS": "hash",
    "LLM_BACKEND": "api",  # always the scripted fake Claude, whatever .env says (never a real CLI / subscription)
    "TELEGRAM_BOT_TOKEN": "",
    "WHATSAPP_INBOUND_TOKEN": "",
})  # fmt: skip

import uvicorn  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.session import get_engine, sessionmaker  # noqa: E402
from app.llm import gateway  # noqa: E402
from app.models import Role  # noqa: E402
from app.services.auth import add_user  # noqa: E402
from tests.fakes import (  # noqa: E402
    FakeAnthropic,
    agent_of,
    chief_reviewer,
    first_user_text,
    is_tool_result_turn,
    last_user_text,
    reply,
    search,
    text,
    tool,
    worker,
)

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


class E2EClaude(FakeAnthropic):
    """Answers like the real team would, from the agent and the conversation (no fixed script)."""

    def __init__(self) -> None:
        super().__init__()
        self.respond_as("Research Analyst", worker("Top 10 diamond companies in Surat"))
        self.respond_as("Sales Writer", self.sales_writer)
        self.respond_as("Content Marketer", self.marketer)

    def _next(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if "extract reusable lessons" in str(kwargs.get("system", "")):
            return reply(text("- Add a sources column so the Board can check every row."), input_tokens=300, output_tokens=20)
        if "Title for a chat" in last_user_text(kwargs):
            return reply(text("Weekly growth plan"), input_tokens=50, output_tokens=5)
        if agent_of(kwargs) == "Chief":
            return self.chief(kwargs)
        return super()._next(kwargs)

    def chief(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        said = last_user_text(kwargs)
        if "New items in your inbox" in said or (is_tool_result_turn(kwargs) and self._in_inbox_run(kwargs)):
            return chief_reviewer(kwargs)
        if is_tool_result_turn(kwargs):
            return reply(text("Done — I've delegated it and will report back here when the results are in."))
        if "competitor" in said.lower():
            return reply(text("Nobody covers this today, so I'm proposing a hire."), tool("hire_agent", HIRE))
        if "diamond" in said.lower():
            return reply(
                text("I'll split this into research and outreach."),
                tool("goal_create", {"title": "Win diamond-sector clients", "kind": "goal"}),
                tool("task_create", {"title": "Research top 10 diamond companies in Surat", "description": "Table with sources.",
                                     "assignee": "Research Analyst", "goal_id": 1, "priority": "high"}),
                tool("task_create", {"title": "Draft outreach for 3 of them", "description": "Short WhatsApp drafts.",
                                     "assignee": "Sales Writer", "goal_id": 1}),
            )  # fmt: skip
        if "slogan" in said.lower():  # chat projects: prove the project's instructions reached the agent
            system = kwargs.get("system") or []
            joined = "".join(b.get("text", "") for b in system) if isinstance(system, list) else str(system)
            m = re.search(r"## Project: ([^\n]+)", joined)
            where = f"Following the {m.group(1)} project rules" if m else "No project rules"
            return reply(text(f"{where}: **Automate the boring, win the deal.**"))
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

    @staticmethod
    def sales_writer(kwargs: dict[str, Any]) -> dict[str, Any]:
        """Follow-up tasks -> a WhatsApp draft for lead #1 (waits in Approvals); other tasks -> a saved deliverable."""
        brief = last_user_text(kwargs) if not is_tool_result_turn(kwargs) else first_user_text(kwargs)
        if "follow up" in brief.lower():
            if is_tool_result_turn(kwargs):
                return reply(text("Drafted a WhatsApp follow-up; it is waiting for the Board's approval."))
            m = re.search(r"Task #(\d+)", brief)
            return reply(tool("send_whatsapp", {"to": "+91 98250 11111", "lead_id": 1,
                                                "message": "Namaste Kiran Gems team! We help Surat diamond firms answer WhatsApp orders in minutes."}),
                         tool("task_update", {"task_id": int(m.group(1)) if m else 0, "status": "review", "result_summary": "Draft waiting in Approvals."}))  # fmt: skip
        return worker("Outreach drafts for 3 diamond companies")(kwargs)

    @staticmethod
    def marketer(kwargs: dict[str, Any]) -> dict[str, Any]:
        """Drafts a LinkedIn post for any task (which must wait for approval), then submits the task."""
        if is_tool_result_turn(kwargs):
            return reply(text("Drafted the post; it is waiting for the Board's approval."))
        m = re.search(r"Task #(\d+)", last_user_text(kwargs))
        if not m:
            return reply(text("Nothing to post."))
        post = "We automated WhatsApp order intake for a Surat textile mill. Result: replies in 2 minutes, not 2 hours."
        return reply(tool("post_linkedin", {"text": post}),
                     tool("task_update", {"task_id": int(m.group(1)), "status": "review", "result_summary": "Post drafted, awaiting approval."}))

    @staticmethod
    def _in_inbox_run(kwargs: dict[str, Any]) -> bool:
        return "New items in your inbox" in first_user_text(kwargs)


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
