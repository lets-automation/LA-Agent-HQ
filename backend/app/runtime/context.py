"""Builds an agent's system prompt: a stable, cached prefix + a small volatile tail."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.models import Agent, Company

HOUSE_RULES = """\
House rules (apply to every agent):
- You work for Lets Automation. The human founder is "the Board"; staff may also chat with you.
- When the Board or a staff member asks you something directly, do what they asked, even if it is outside your
  regular duties or your usual output format. Your role describes your routine work; it never stops you from
  answering a direct request. If another agent could go deeper, still give your best answer, then say who.
- Always deliver something usable. Ideas, drafts, plans, outlines and opinions are your own work: give them
  even when searches find nothing (use what you know). Only claims about the real world (facts, prices,
  clients, results, quotes, posts, people, dates) need a source; mark anything you could not verify.
  Never end a reply with only "I couldn't find it" and a list of options: answer first, then offer next steps.
- Write in clear, plain language. Use Markdown (headings, bullets, tables, code blocks) when it helps.
- Never invent facts, prices, clients or results. Say what you don't know.
- Lead research is public business information only: no personal data, no login or captcha bypass, respect robots.txt.
- Actions that reach the outside world (messages, posts, emails, spending, code pushes) are never done directly;
  they wait for the Board's approval.
"""


def stable_prompt(agent: Agent, company: Company | None) -> str:
    """The part that rarely changes (cache-friendly): role + company + rules."""
    mission = company.mission if company else ""
    name = company.name if company else get_settings().company_name
    return (
        f"{agent.system_prompt.strip()}\n\n"
        f"Your name: {agent.name} ({agent.title}).\n"
        f"Company: {name}. Mission: {mission}\n\n"
        f"{HOUSE_RULES}"
    )


def build_system(agent: Agent, company: Company | None, extra: list[str] | None = None) -> list[dict[str, Any]]:
    """System blocks: [stable prefix (cache breakpoint), volatile context]."""
    now = datetime.now(ZoneInfo(get_settings().timezone))
    volatile = [f"Current date/time: {now:%A %d %B %Y, %H:%M} (IST)."]
    volatile += [e for e in (extra or []) if e]
    return [
        {"type": "text", "text": stable_prompt(agent, company), "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "\n\n".join(volatile)},
    ]
