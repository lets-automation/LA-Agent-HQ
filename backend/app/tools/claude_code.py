"""delegate_to_claude_code: after the Board approves, start a Claude Code cloud session via a routine's API trigger.

The routine lives on the founder's own claude.ai account (see docs/claude-code-bridge.md). Its trigger token
(`ROUTINE_FIRE_TOKEN`) can only fire that one routine; it is never used for model calls (those use
ANTHROPIC_API_KEY via the gateway). Sessions bill to the claude.ai subscription, not the API budget.

Endpoint (research preview, documented at code.claude.com/docs/en/routines and
platform.claude.com/docs/en/api/claude-code/routines-fire):
  POST https://api.anthropic.com/v1/claude_code/routines/<trig_…>/fire   body {"text": "..."} (≤ 65,536 chars)
  -> 200 {"type": "routine_fire", "claude_code_session_id": "...", "claude_code_session_url": "https://claude.ai/code/..."}
There is no idempotency key, so each approval fires exactly once (approvals can only be decided once).
"""

from __future__ import annotations

import re

import httpx
from pydantic import BaseModel, Field

from app.config import get_settings
from app.db.session import sessionmaker
from app.models import Agent, Task
from app.services import tasks as task_svc
from app.tools.base import Tool, ToolContext, ToolError, founders_integration, register

FIRE_URL = re.compile(r"^https://api\.anthropic\.com/v1/claude_code/routines/[A-Za-z0-9_]+/fire$")
MAX_TEXT = 65_536
TIMEOUT_S = 30


class DelegateInput(BaseModel):
    task_id: int = Field(description="The task this coding work belongs to (the session link is saved on it)")
    instructions: str = Field(
        min_length=50,
        description="Complete, self-contained brief for Claude Code: repository/area, goal, constraints, acceptance criteria, "
        "and how to verify (tests to run). It runs unattended, so leave nothing implicit.",
    )


def _payload(task: Task, args: DelegateInput) -> str:
    return f"Lets Automation task #{task.id}: {task.title}\n\n{args.instructions.strip()}"


async def _check(_ctx: ToolContext, args: DelegateInput) -> None:
    founders_integration("The Claude Code routine")
    s = get_settings()
    if not s.routine_fire_url or not s.routine_fire_token:
        raise ToolError("The Claude Code bridge isn't set up (ROUTINE_FIRE_URL / ROUTINE_FIRE_TOKEN). Ask the Board, or write a spec instead.")
    async with sessionmaker()() as db:
        task = await db.get(Task, args.task_id)
    if task is None:
        raise ToolError(f"Task #{args.task_id} doesn't exist.")
    if len(_payload(task, args)) > MAX_TEXT:
        raise ToolError(f"The brief is too long for Claude Code (max {MAX_TEXT:,} characters). Shorten it.")


async def _fire(ctx: ToolContext, args: DelegateInput) -> str:
    founders_integration("The Claude Code routine")
    s = get_settings()
    if not FIRE_URL.match(s.routine_fire_url):
        raise ToolError("ROUTINE_FIRE_URL must look like https://api.anthropic.com/v1/claude_code/routines/trig_…/fire")
    async with sessionmaker()() as db:
        task = await db.get(Task, args.task_id)
        if task is None:
            raise ToolError(f"Task #{args.task_id} no longer exists.")
        text = _payload(task, args)
    headers = {
        "Authorization": f"Bearer {s.routine_fire_token}",
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "experimental-cc-routine-2026-04-01",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            r = await client.post(s.routine_fire_url, json={"text": text}, headers=headers)
        except httpx.HTTPError as exc:
            raise ToolError(f"Couldn't reach Claude Code ({exc.__class__.__name__}). Nothing was started.") from exc
    if r.status_code != 200:
        try:
            err = r.json().get("error", {})
        except ValueError:
            err = {}
        hint = {
            401: "the routine token was rejected (regenerate it and update ROUTINE_FIRE_TOKEN)",
            404: "the routine doesn't exist (check ROUTINE_FIRE_URL)",
            429: f"the hourly routine limit was reached (retry after {r.headers.get('retry-after', 'a while')})",
        }.get(r.status_code, err.get("message") or f"HTTP {r.status_code}")
        raise ToolError(f"Claude Code didn't start: {hint}.")
    url = str(r.json().get("claude_code_session_url") or "")
    if not url.startswith("https://"):
        raise ToolError("Claude Code answered without a session link.")
    async with sessionmaker()() as db:
        task = await db.get(Task, args.task_id)
        if task is not None:
            task.links = [*(task.links or []), {"label": "Claude Code session", "url": url}]
            agent = await db.get(Agent, ctx.agent_id) if ctx.agent_id else None
            if agent is not None:
                await task_svc.add_comment(db, task, author_type="agent", author_id=agent.id,
                                           body=f"Started a Claude Code session for this task: {url}")  # fmt: skip
            await db.commit()  # no wake: the session runs on claude.ai; the agent hears via its approval result
    return f"Claude Code session started: {url}"


register(Tool(
    name="delegate_to_claude_code",
    description=(
        "Hand well-specified coding work to Claude Code (a cloud session on the founder's claude.ai account, working in "
        "the routine's GitHub repo and pushing to a claude/ branch). Needs the Board's approval; the session link is "
        "saved on the task."
    ),
    input_model=DelegateInput, side_effect="external", handler=_fire, pre_check=_check,
    status=lambda a: f"Claude Code for task #{a.task_id}",
    preview=lambda a: f"Start a Claude Code session for task #{a.task_id}:\n\n{a.instructions}",
))  # fmt: skip
