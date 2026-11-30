"""Two-way outreach: log every message to/from a lead, handle replies, run the follow-up sequence.

- Sent (approved send_whatsapp/send_email): logged, lead `contacted`, the next follow-up is scheduled
  (`delays_hours[step]` after the send, step = messages since their last reply).
- Reply (WhatsApp webhook): logged, lead `replied`, the sequence stops, and the follow-up agent (Sales Writer by
  default) gets a task to draft an answer. The answer still goes through Board approval.
- Due follow-up (scheduler): the follow-up agent gets a task with the conversation so far to draft follow-up #n.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenancy
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Agent, AgentStatus, Company, Lead, LeadMessage, LeadStatus, Task, TaskPriority, TaskStatus
from app.runtime.queue import commit_and_wake
from app.services import leads as lead_svc
from app.services import tasks as task_svc

log = logging.getLogger(__name__)

FOLLOWUP_DEFAULTS: dict[str, Any] = {"enabled": True, "delays_hours": [24, 48, 168], "agent_id": None}
HISTORY_IN_TASK = 12  # last messages quoted in a reply/follow-up task
OPEN = (TaskStatus.backlog, TaskStatus.todo, TaskStatus.in_progress, TaskStatus.review, TaskStatus.blocked)


def followup_settings(company: Company | None) -> dict[str, Any]:
    raw = ((company.settings_json or {}).get("followups") if company is not None else None) or {}
    out = {**FOLLOWUP_DEFAULTS, **{k: v for k, v in raw.items() if k in FOLLOWUP_DEFAULTS}}
    out["delays_hours"] = [max(1, int(h)) for h in out["delays_hours"]][:6]
    return out


async def _company(db: AsyncSession) -> Company | None:
    return await tenancy.current_row(db)


async def followup_agent(db: AsyncSession, company: Company | None) -> Agent | None:
    """Who drafts replies and follow-ups: the chosen agent, else an active agent that can send WhatsApp."""
    chosen = followup_settings(company)["agent_id"]
    if chosen:
        agent = await db.get(Agent, int(chosen))
        if agent is not None and agent.status == AgentStatus.active:
            return agent
    agents = (await db.execute(select(Agent).where(Agent.status == AgentStatus.active).order_by(Agent.is_chief, Agent.id))).scalars().all()
    for a in agents:
        if "send_whatsapp" in (a.tools or []):
            return a
    return next((a for a in agents if a.is_chief), None)


async def history_text(db: AsyncSession, lead_id: int, limit: int = HISTORY_IN_TASK) -> str:
    rows = list((await db.execute(select(LeadMessage).where(LeadMessage.lead_id == lead_id)
                                  .order_by(LeadMessage.id.desc()).limit(limit))).scalars())[::-1]  # fmt: skip
    if not rows:
        return "(no messages yet)"
    return "\n".join(f"[{m.created_at:%d %b %H:%M}] {'THEM' if m.direction == 'in' else 'US'} ({m.channel}): {m.body}" for m in rows)


async def _open_task(db: AsyncSession, lead_id: int, marker: str) -> Task | None:
    return (await db.execute(select(Task).where(Task.status.in_(OPEN), Task.description.contains(f"[{marker} lead #{lead_id}]")))).scalars().first()


def _lead_line(lead: Lead) -> str:
    bits = [lead.company, lead.industry or "", lead.city or ""]
    return " · ".join(b for b in bits if b) + (f" · {lead.phone}" if lead.phone else "") + (f" · {lead.email}" if lead.email else "")


async def record_sent(lead_id: int | None, channel: str, body: str, approval_id: int | None = None) -> None:
    """After an approved message really went out."""
    if lead_id is None:
        return
    async with sessionmaker()() as db:
        lead = await db.get(Lead, lead_id)
        if lead is None:
            return
        db.add(LeadMessage(lead_id=lead.id, channel=channel, direction="out", body=body, approval_id=approval_id))
        now = utcnow()
        lead.last_contacted_at = now
        if lead.status in (LeadStatus.new, LeadStatus.drafted, LeadStatus.contacted):
            lead.status = LeadStatus.contacted
        lead.followup_step = (lead.followup_step or 0) + 1
        cfg = followup_settings(await _company(db))
        delays = cfg["delays_hours"]
        due = cfg["enabled"] and lead.status == LeadStatus.contacted and lead.followup_step <= len(delays)
        lead.next_followup_at = now + timedelta(hours=delays[lead.followup_step - 1]) if due else None
        await db.commit()


async def record_inbound(phone: str, body: str, *, name: str | None = None, external_id: str | None = None,
                         channel: str = "whatsapp") -> dict[str, Any]:  # fmt: skip
    """A lead (or a new contact) wrote to us. Returns {"lead_id", "duplicate", "task_id"}."""
    key = lead_svc.normalize_phone(phone)
    if not key or not body.strip():
        raise ValueError("A reply needs a phone number and some text.")
    async with sessionmaker()() as db:
        if external_id and (await db.execute(select(LeadMessage.id).where(LeadMessage.external_id == external_id))).first():
            return {"lead_id": None, "duplicate": True, "task_id": None}
        lead = (await db.execute(select(Lead).where(Lead.phone_key == key))).scalars().first()
        created = lead is None
        if lead is None:  # someone wrote to us first: they're a lead now (they contacted the business)
            lead = Lead(company=(name or f"WhatsApp {phone}").strip()[:200], phone=phone.strip()[:40], status=LeadStatus.replied,
                        created_by=f"inbound:{channel}", notes="Wrote to us on WhatsApp first.")  # fmt: skip
            lead_svc.refresh_keys(lead)
            db.add(lead)
            await db.flush()
        db.add(LeadMessage(lead_id=lead.id, channel=channel, direction="in", body=body.strip()[:8000], external_id=external_id))
        try:
            await db.flush()
        except IntegrityError:  # the same webhook delivered twice at once
            await db.rollback()
            return {"lead_id": None, "duplicate": True, "task_id": None}
        lead.last_inbound_at = utcnow()
        if lead.status in (LeadStatus.new, LeadStatus.drafted, LeadStatus.contacted, LeadStatus.lost):
            lead.status = LeadStatus.replied
        lead.followup_step, lead.next_followup_at = 0, None  # a reply stops the sequence

        company = await _company(db)
        agent = await followup_agent(db, company)
        task_id = None
        task = await _open_task(db, lead.id, "reply to")
        if task is not None:  # already working on an answer: add the new message to it
            await task_svc.add_comment(db, task, author_type="system", author_id=0, body=f"New message from {lead.company}: {body.strip()[:2000]}")
            task_id = task.id
        elif agent is not None:
            history = await history_text(db, lead.id)
            task = await task_svc.create_task(
                db, title=f"Reply to {lead.company} on WhatsApp", created_by="system:whatsapp", assignee_id=agent.id,
                priority=TaskPriority.high,
                description=(f"[reply to lead #{lead.id}] {lead.company} wrote to us{' for the first time' if created else ''}.\n"
                             f"Lead: {_lead_line(lead)} (status: {lead.status.value})\n\nConversation:\n{history}\n\n"
                             f"Draft a short, helpful answer in their language and submit it with send_whatsapp (to: {lead.phone}, "
                             f"lead_id: {lead.id}). If they ask for a meeting or a price, answer from our knowledge base and say "
                             "so in the task result. Update the lead's notes with anything important (leads_upsert)."),
            )  # fmt: skip
            task_id = task.id
        lead_id, company_name = lead.id, lead.company
        await commit_and_wake(db)

    from app.services import alerts  # local: avoid an import cycle through the gateway

    await alerts.fire(f"lead_reply:{external_id or f'{lead_id}:{utcnow().isoformat()}'}", kind="lead", level="info",
                      title=f"{company_name} replied on WhatsApp", body=body.strip()[:300], link="/leads")  # fmt: skip
    return {"lead_id": lead_id, "duplicate": False, "task_id": task_id}


async def dispatch_due_followups(limit: int = 20) -> list[int]:
    """Scheduler: turn due follow-ups into tasks for the follow-up agent. Returns created task ids."""
    created: list[int] = []
    async with sessionmaker()() as db:
        company = await _company(db)
        cfg = followup_settings(company)
        if not cfg["enabled"]:
            return []
        due = list((await db.execute(select(Lead).where(Lead.next_followup_at.is_not(None), Lead.next_followup_at <= utcnow())
                                     .order_by(Lead.next_followup_at).limit(limit))).scalars())  # fmt: skip
        if not due:
            return []
        agent = await followup_agent(db, company)
        total = len(cfg["delays_hours"])
        for lead in due:
            lead.next_followup_at = None  # rescheduled when the follow-up is actually sent
            if agent is None or lead.status != LeadStatus.contacted or await _open_task(db, lead.id, "follow up"):
                continue
            step = lead.followup_step
            channel = "send_whatsapp" if lead.phone else "send_email"
            task = await task_svc.create_task(
                db, title=f"Follow up {step} of {total}: {lead.company}", created_by="system:followups", assignee_id=agent.id,
                description=(f"[follow up lead #{lead.id}] No reply yet from {lead.company} since our last message.\n"
                             f"Lead: {_lead_line(lead)}\n\nConversation:\n{await history_text(db, lead.id)}\n\n"
                             f"Write follow-up {step} of {total}: short, friendly, adds something new (an idea, a result, a "
                             f"question), never pushy, in their language. Submit it with {channel} (lead_id: {lead.id}). "
                             + ("This is the last follow-up: make it easy to say 'not now'." if step >= total else "")),
            )  # fmt: skip
            created.append(task.id)
        await commit_and_wake(db)
    return created


def message_out(m: LeadMessage) -> dict[str, Any]:
    return {"id": m.id, "channel": m.channel, "direction": m.direction, "body": m.body, "approval_id": m.approval_id,
            "created_at": m.created_at.isoformat() if m.created_at else None}  # fmt: skip
