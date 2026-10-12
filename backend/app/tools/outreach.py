"""Outreach (external → Board approval first): WhatsApp via your WhatsApp agent/API webhook, email via SMTP."""

from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
from email.message import EmailMessage

import httpx
from pydantic import BaseModel, EmailStr, Field

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Lead, LeadStatus
from app.tools.base import Tool, ToolContext, ToolError, register

TIMEOUT_S = 20


async def _lead_status(lead_id: int | None, status: LeadStatus, *, contacted: bool = False) -> None:
    if lead_id is None:
        return
    async with sessionmaker()() as db:
        lead = await db.get(Lead, lead_id)
        if lead is not None:
            lead.status = status
            if contacted:
                lead.last_contacted_at = utcnow()
            await db.commit()


async def _check_lead(lead_id: int | None) -> None:
    if lead_id is None:
        return
    async with sessionmaker()() as db:
        if await db.get(Lead, lead_id) is None:
            raise ToolError(f"Lead #{lead_id} doesn't exist (use leads_query).")


# --- WhatsApp -------------------------------------------------------------------------------------------------------


class WhatsAppInput(BaseModel):
    to: str = Field(description="Business WhatsApp number with country code, e.g. +91 98250 12345")
    message: str = Field(min_length=1, max_length=4000, description="The exact message to send")
    lead_id: int | None = Field(default=None, description="The lead this is for (its status becomes 'drafted', then 'contacted')")


async def _whatsapp_check(_ctx: ToolContext, args: WhatsAppInput) -> None:
    if not 10 <= len(re.sub(r"\D", "", args.to)) <= 13:
        raise ToolError("That doesn't look like a phone number with country code, e.g. +91 98250 12345.")
    await _check_lead(args.lead_id)
    await _lead_status(args.lead_id, LeadStatus.drafted)  # the draft now waits in Approvals


async def _whatsapp(_ctx: ToolContext, args: WhatsAppInput) -> str:
    s = get_settings()
    if not s.whatsapp_webhook_url:
        return "Approved, but WhatsApp isn't connected (WHATSAPP_WEBHOOK_URL), so it was NOT sent. Copy the message and send it yourself."
    headers = {"Authorization": f"Bearer {s.whatsapp_webhook_token}"} if s.whatsapp_webhook_token else {}
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            r = await client.post(s.whatsapp_webhook_url, json={"to": args.to, "message": args.message, "lead_id": args.lead_id}, headers=headers)
        except httpx.HTTPError as exc:
            raise ToolError(f"Couldn't reach the WhatsApp service ({exc.__class__.__name__}).") from exc
    if r.status_code >= 300:
        raise ToolError(f"The WhatsApp service answered HTTP {r.status_code}: {r.text[:200]}")
    await _lead_status(args.lead_id, LeadStatus.contacted, contacted=True)
    return f"WhatsApp message sent to {args.to}."


# --- Email -----------------------------------------------------------------------------------------------------------


class EmailInput(BaseModel):
    to: EmailStr = Field(description="Business email address")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20_000, description="Plain-text email body, signed as Lets Automation")
    lead_id: int | None = None


async def _email_check(_ctx: ToolContext, args: EmailInput) -> None:
    await _check_lead(args.lead_id)
    await _lead_status(args.lead_id, LeadStatus.drafted)


def _smtp_send(msg: EmailMessage) -> None:
    s = get_settings()
    context = ssl.create_default_context()
    if s.smtp_port == 465:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=TIMEOUT_S, context=context) as smtp:
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=TIMEOUT_S) as smtp:
        if s.smtp_starttls:
            smtp.starttls(context=context)
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


async def _email(_ctx: ToolContext, args: EmailInput) -> str:
    s = get_settings()
    if not s.smtp_host or not s.smtp_from:
        return "Approved, but email isn't connected (SMTP_HOST / SMTP_FROM), so it was NOT sent. Copy it and send it yourself."
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, str(args.to), args.subject
    msg.set_content(args.body)
    try:
        await asyncio.to_thread(_smtp_send, msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise ToolError(f"The mail server refused it: {exc.__class__.__name__}: {str(exc)[:200]}") from exc
    await _lead_status(args.lead_id, LeadStatus.contacted, contacted=True)
    return f"Email sent to {args.to}."


register(Tool(
    name="send_whatsapp",
    description="Send a WhatsApp message to a business (waits for the Board's approval; the Board may edit it). Short, personal, one call-to-action.",
    input_model=WhatsAppInput, side_effect="external", handler=_whatsapp, pre_check=_whatsapp_check,
    status=lambda a: f"WhatsApp to {a.to}", preview=lambda a: f"WhatsApp to {a.to}" + (f" (lead #{a.lead_id})" if a.lead_id else "") + f":\n\n{a.message}",
))  # fmt: skip
register(Tool(
    name="send_email",
    description="Send an email to a business (waits for the Board's approval; the Board may edit it).",
    input_model=EmailInput, side_effect="external", handler=_email, pre_check=_email_check,
    status=lambda a: f"Email to {a.to}",
    preview=lambda a: f"Email to {a.to}" + (f" (lead #{a.lead_id})" if a.lead_id else "") + f"\nSubject: {a.subject}\n\n{a.body}",
))  # fmt: skip
