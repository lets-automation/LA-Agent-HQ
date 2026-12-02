"""Watchers: check a public page or RSS feed every N minutes (no AI call) and act when it changes.

Conditions: `change` (anything in the readable text changed), `contains` (a keyword appeared), `missing` (a
keyword disappeared). Actions: `alert` (bell + Telegram) or `task` (the chosen agent gets a task with what
changed). The first check only records a baseline. robots.txt is respected; pages are fetched with a plain GET.
"""

from __future__ import annotations

import difflib
import hashlib
import html
import logging
import re
import time
from datetime import timedelta
from typing import Any
from urllib import robotparser
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, TaskPriority, Watcher
from app.services.netguard import BlockedURL, check_public_url

log = logging.getLogger(__name__)

USER_AGENT = "LA-Agent-HQ-Watcher/1.0 (+public page change monitor)"
MAX_BYTES = 2_000_000
MAX_TEXT = 60_000
MIN_EVERY_MINUTES = 15
TIMEOUT_S = 20
_robots: dict[str, tuple[float, robotparser.RobotFileParser | None]] = {}


class WatcherError(Exception):
    """Plain-language problem fetching the page."""


def page_text(body: str, content_type: str) -> str:
    """Readable text of a page or feed (scripts/styles/tags removed, whitespace collapsed)."""
    if "xml" in content_type or body.lstrip().startswith("<?xml") or "<rss" in body[:500] or "<feed" in body[:500]:
        items = re.findall(r"<(?:item|entry)\b.*?</(?:item|entry)>", body, re.DOTALL | re.IGNORECASE)
        lines = []
        for it in items[:100]:
            title = re.search(r"<title[^>]*>(.*?)</title>", it, re.DOTALL | re.IGNORECASE)
            link = re.search(r"<link[^>]*?(?:href=\"([^\"]+)\"[^>]*/?>|>(.*?)</link>)", it, re.DOTALL | re.IGNORECASE)
            t = re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", title.group(1) if title else "").strip()
            u = (link.group(1) or link.group(2) or "").strip() if link else ""
            lines.append(html.unescape(f"{t} {u}".strip()))
        return "\n".join(line for line in lines if line)[:MAX_TEXT]
    body = re.sub(r"(?is)<(script|style|noscript|svg|head)\b.*?</\1>", " ", body)
    body = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|article)>", "\n", body)
    text = html.unescape(re.sub(r"<[^>]+>", " ", body))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:MAX_TEXT]


async def _allowed(client: httpx.AsyncClient, url: str) -> bool:
    parts = urlparse(url)
    root = f"{parts.scheme}://{parts.netloc}"
    cached = _robots.get(root)
    if cached is None or time.monotonic() - cached[0] > 3600:
        parser: robotparser.RobotFileParser | None = None
        try:
            r = await client.get(f"{root}/robots.txt", timeout=10)
            if r.status_code == 200:
                parser = robotparser.RobotFileParser()
                parser.parse(r.text.splitlines())
        except httpx.HTTPError:
            parser = None
        _robots[root] = cached = (time.monotonic(), parser)
    parser = cached[1]
    return parser is None or parser.can_fetch(USER_AGENT, url)


MAX_REDIRECTS = 5


async def fetch_text(url: str) -> str:
    """The page's readable text. Public addresses only (every redirect is checked too); at most MAX_BYTES read."""
    async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                await check_public_url(url)
            except BlockedURL as exc:
                raise WatcherError(str(exc)) from exc
            if not await _allowed(client, url):
                raise WatcherError("This site's robots.txt doesn't allow automated checks of that page.")
            try:
                async with client.stream("GET", url) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = str(r.url.join(r.headers["location"]))
                        continue
                    if r.status_code >= 400:
                        raise WatcherError(f"The page answered HTTP {r.status_code}.")
                    body = b""
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) >= MAX_BYTES:
                            break
                    return page_text(body[:MAX_BYTES].decode(r.encoding or "utf-8", "replace"), r.headers.get("content-type", ""))
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                raise WatcherError(f"Couldn't load the page ({exc.__class__.__name__}).") from exc
    raise WatcherError("The page redirects too many times.")


def changes_summary(old: str, new: str, limit: int = 15) -> str:
    added = [line[1:].strip() for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
             if line.startswith("+") and not line.startswith("+++") and line[1:].strip()]  # fmt: skip
    removed = [line[1:].strip() for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
               if line.startswith("-") and not line.startswith("---") and line[1:].strip()]  # fmt: skip
    parts = []
    if added:
        parts.append("New:\n" + "\n".join(f"+ {line[:300]}" for line in added[:limit]))
    if removed:
        parts.append("Gone:\n" + "\n".join(f"- {line[:300]}" for line in removed[: max(3, limit // 3)]))
    return "\n\n".join(parts) or "The page changed (formatting only)."


def decide(w: Watcher, text: str) -> tuple[bool, str]:
    """(should act?, what happened). The first check is a baseline."""
    if w.last_hash is None:
        return False, "Baseline saved."
    kw = w.keyword.strip().lower()
    if w.condition == "contains" and kw:
        was, now = kw in (w.last_text or "").lower(), kw in text.lower()
        return (now and not was), f"“{w.keyword}” appeared." if now and not was else ""
    if w.condition == "missing" and kw:
        was, now = kw in (w.last_text or "").lower(), kw in text.lower()
        return (was and not now), f"“{w.keyword}” is gone." if was and not now else ""
    changed = hashlib.sha256(text.encode()).hexdigest() != w.last_hash
    return changed, changes_summary(w.last_text or "", text) if changed else ""


async def check(db: AsyncSession, w: Watcher) -> dict[str, Any]:
    """Fetch, compare, act. Caller commits (with commit_and_wake when a task was created)."""
    from app.services import tasks as task_svc

    w.last_checked_at = utcnow()
    try:
        text = await fetch_text(w.url)
    except WatcherError as exc:
        w.last_error = str(exc)
        return {"ok": False, "error": str(exc)}
    w.last_error = None
    fire, what = decide(w, text)
    w.last_hash, w.last_text = hashlib.sha256(text.encode()).hexdigest(), text
    result: dict[str, Any] = {"ok": True, "fired": fire, "what": what}
    if not fire:
        return result
    w.last_changed_at, w.fired = utcnow(), (w.fired or 0) + 1
    if w.action == "task" and w.agent_id:
        agent = await db.get(Agent, w.agent_id)
        if agent is not None and agent.status == AgentStatus.active:
            task = await task_svc.create_task(
                db, title=f"Watcher: {w.name}", created_by="system:watcher", assignee_id=agent.id, priority=TaskPriority.high,
                description=f"{w.instruction.strip() or 'Look at what changed and tell the Board what matters.'}\n\nPage: {w.url}\n\n{what[:6000]}",
            )  # fmt: skip
            result["task_id"] = task.id
    db.info.setdefault("watcher_alerts", []).append((w.id, w.name, w.url, what))
    return result


async def run_due(limit: int = 20) -> int:
    """Scheduler: check every enabled watcher whose interval has passed. Returns how many were checked."""
    from app.runtime.queue import commit_and_wake
    from app.services import alerts

    async with sessionmaker()() as db:
        now = utcnow()
        due = [w for w in (await db.execute(select(Watcher).where(Watcher.enabled.is_(True)).order_by(Watcher.id))).scalars()
               if w.last_checked_at is None or now - w.last_checked_at >= timedelta(minutes=max(MIN_EVERY_MINUTES, w.every_minutes))][:limit]  # fmt: skip
        for w in due:
            try:
                async with db.begin_nested():  # one watcher's problem never stops (or rolls back) the others
                    await check(db, w)
            except Exception:  # noqa: BLE001
                log.exception("watcher %s failed", w.id)
                w.last_checked_at, w.last_error = now, "Unexpected problem checking this page (see server log)."
        fired = db.info.pop("watcher_alerts", [])
        await commit_and_wake(db)
    for wid, name, url, what in fired:
        await alerts.fire(f"watcher:{wid}:{utcnow().isoformat()}", kind="watcher", level="info", title=f"{name} changed",
                          body=what[:600], link=url)  # fmt: skip
    return len(due)


def watcher_out(w: Watcher, agent_name: str | None = None) -> dict[str, Any]:
    return {"id": w.id, "name": w.name, "url": w.url, "every_minutes": w.every_minutes, "condition": w.condition, "keyword": w.keyword,
            "action": w.action, "agent_id": w.agent_id, "agent_name": agent_name, "instruction": w.instruction, "enabled": w.enabled,
            "last_checked_at": w.last_checked_at.isoformat() if w.last_checked_at else None,
            "last_changed_at": w.last_changed_at.isoformat() if w.last_changed_at else None,
            "last_error": w.last_error, "fired": w.fired, "preview": (w.last_text or "")[:400]}  # fmt: skip
