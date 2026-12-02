"""External tools that only run after the Board approves: generic HTTP calls and LinkedIn posts."""

from __future__ import annotations

import json
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from app.config import get_settings
from app.db import tenancy
from app.db.session import sessionmaker
from app.tools.base import Tool, ToolContext, ToolError, founders_integration, register

TIMEOUT_S = 20


async def http_allowlist() -> list[str]:
    """Domains agents may call with http_request (Settings → HTTP allowlist). Empty = none."""
    async with sessionmaker()() as db:
        company = await tenancy.current_row(db)
    return [d.strip().lower() for d in ((company.settings_json or {}).get("http_allowlist") or []) if d.strip()] if company else []


def _host_allowed(url: str, allowed: list[str]) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(host == d or host.endswith("." + d) for d in allowed)


class HttpInput(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    url: str = Field(description="https URL on an allowlisted domain")
    json_body: dict[str, Any] | None = Field(default=None, description="JSON body to send")
    purpose: str = Field(description="One sentence: why this call is needed (shown to the Board)")


async def _http_check(_ctx: ToolContext, args: HttpInput) -> None:
    allowed = await http_allowlist()
    if not _host_allowed(args.url, allowed):
        raise ToolError(
            f"{urlparse(args.url).hostname or args.url} isn't on the HTTP allowlist "
            f"({', '.join(allowed) or 'empty'}). Ask the Board to add it in Settings, or use another way."
        )


async def _http(_ctx: ToolContext, args: HttpInput) -> str:
    await _http_check(_ctx, args)  # the allowlist may have changed since the request was filed
    async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client:
        try:
            r = await client.request(args.method, args.url, json=args.json_body)
        except httpx.HTTPError as exc:
            raise ToolError(f"Request failed: {exc.__class__.__name__}") from exc
    body = r.text[:2000]
    return f"HTTP {r.status_code}. Response: {body}"


def _http_preview(a: HttpInput) -> str:
    body = f" with {json.dumps(a.json_body, ensure_ascii=False)[:400]}" if a.json_body else ""
    return f"{a.method} {a.url}{body} — {a.purpose}"


class LinkedInInput(BaseModel):
    text: str = Field(description="The full post text, ready to publish")
    image_idea: str = Field(default="", description="Optional: what image/carousel should go with it")


async def _linkedin_check(_ctx: ToolContext, args: LinkedInInput) -> None:
    founders_integration("LinkedIn posting")


async def _linkedin(_ctx: ToolContext, args: LinkedInInput) -> str:
    founders_integration("LinkedIn posting")
    url = get_settings().linkedin_webhook_url
    if not url:
        return "Approved. LinkedIn isn't connected, so it was not auto-posted: copy the text from Approvals and post it."
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            r = await client.post(url, json={"text": args.text, "image_idea": args.image_idea})
        except httpx.HTTPError as exc:
            raise ToolError(f"Couldn't reach the LinkedIn webhook ({exc.__class__.__name__}).") from exc
    if r.status_code >= 300:
        raise ToolError(f"The LinkedIn webhook answered HTTP {r.status_code}.")
    return "Posted to LinkedIn via the webhook."


register(Tool(
    name="http_request",
    description="Call an external HTTP API on an allowlisted domain (needs the Board's approval before it is sent).",
    input_model=HttpInput, side_effect="external", handler=_http, pre_check=_http_check,
    status=lambda a: f"{a.method} {urlparse(a.url).hostname}", preview=_http_preview,
))  # fmt: skip
register(Tool(
    name="post_linkedin",
    description="Publish a LinkedIn post for Lets Automation (waits for the Board's approval; the Board may edit it).",
    input_model=LinkedInInput, side_effect="external", handler=_linkedin, pre_check=_linkedin_check,
    status=lambda a: "LinkedIn post", preview=lambda a: f"LinkedIn post:\n\n{a.text}",
))  # fmt: skip
