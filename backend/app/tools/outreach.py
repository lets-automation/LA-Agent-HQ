"""Outreach (external → Board approval first): WhatsApp via your WhatsApp agent/API webhook, email via SMTP."""

from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage
from typing import Any

import httpx
from pydantic import BaseModel, EmailStr, Field

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Lead, LeadStatus
from app.services import outreach
from app.tools.base import Tool, ToolContext, ToolError, founders_integration, register

TIMEOUT_S = 20


async def _lead_status(lead_id: int | None, status: LeadStatus) -> None:
    if lead_id is None:
        return
    async with sessionmaker()() as db:
        lead = await db.get(Lead, lead_id)
        if lead is not None and lead.status in (LeadStatus.new, LeadStatus.contacted, LeadStatus.drafted):
            lead.status = status  # a draft never downgrades a lead that already replied or met us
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
    founders_integration("WhatsApp sending")
    if not 10 <= len(re.sub(r"\D", "", args.to)) <= 13:
        raise ToolError("That doesn't look like a phone number with country code, e.g. +91 98250 12345.")
    await _check_lead(args.lead_id)
    await _lead_status(args.lead_id, LeadStatus.drafted)  # the draft now waits in Approvals


def _wa_digits(to: str) -> str:
    digits = re.sub(r"\D", "", to)
    return "91" + digits if len(digits) == 10 else digits  # bare Indian mobile number


async def _send_cloud_api(args: WhatsAppInput) -> None:
    """Meta WhatsApp Cloud API: free text inside the 24 h window after their last message, else the template."""
    s = get_settings()
    in_window = False
    if args.lead_id is not None:
        async with sessionmaker()() as db:
            lead = await db.get(Lead, args.lead_id)
            in_window = bool(lead and lead.last_inbound_at and utcnow() - lead.last_inbound_at < timedelta(hours=23, minutes=50))
    payload: dict[str, Any] = {"messaging_product": "whatsapp", "to": _wa_digits(args.to)}
    if in_window or not s.whatsapp_template_name:
        payload |= {"type": "text", "text": {"body": args.message, "preview_url": True}}
    else:
        param = " ".join(args.message.split())[:1000]  # template variables can't hold newlines
        payload |= {"type": "template", "template": {"name": s.whatsapp_template_name, "language": {"code": s.whatsapp_template_lang},
                                                      "components": [{"type": "body", "parameters": [{"type": "text", "text": param}]}]}}  # fmt: skip
    url = f"https://graph.facebook.com/{s.whatsapp_graph_version}/{s.whatsapp_phone_number_id}/messages"
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            r = await client.post(url, json=payload, headers={"Authorization": f"Bearer {s.whatsapp_cloud_token}"})
        except httpx.HTTPError as exc:
            raise ToolError(f"Couldn't reach WhatsApp ({exc.__class__.__name__}).") from exc
    if r.status_code < 300:
        return
    err = (r.json().get("error") or {}) if r.headers.get("content-type", "").startswith("application/json") else {}
    if err.get("code") in (131047, 131026, 470):
        raise ToolError("WhatsApp only allows a free-form message within 24 hours of the lead's last message. Set "
                        "WHATSAPP_TEMPLATE_NAME to an approved template for first messages and follow-ups, then retry.")  # fmt: skip
    raise ToolError(f"WhatsApp refused the message (HTTP {r.status_code}): {str(err.get('message') or r.text)[:200]}")


async def send_raw(args: WhatsAppInput) -> bool:
    """Send through the Cloud API or the webhook. False when WhatsApp isn't connected. Raises ToolError."""
    s = get_settings()
    if s.whatsapp_cloud_token and s.whatsapp_phone_number_id:
        await _send_cloud_api(args)
        return True
    if not s.whatsapp_webhook_url:
        return False
    headers = {"Authorization": f"Bearer {s.whatsapp_webhook_token}"} if s.whatsapp_webhook_token else {}
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            r = await client.post(s.whatsapp_webhook_url, json={"to": args.to, "message": args.message, "lead_id": args.lead_id}, headers=headers)
        except httpx.HTTPError as exc:
            raise ToolError(f"Couldn't reach the WhatsApp service ({exc.__class__.__name__}).") from exc
    if r.status_code >= 300:
        raise ToolError(f"The WhatsApp service answered HTTP {r.status_code}: {r.text[:200]}")
    return True


async def _whatsapp(ctx: ToolContext, args: WhatsAppInput) -> str:
    founders_integration("WhatsApp sending")
    s = get_settings()
    if s.whatsapp_cloud_token and s.whatsapp_phone_number_id:
        await _send_cloud_api(args)
        await outreach.record_sent(args.lead_id, "whatsapp", args.message, ctx.approval_id)
        return f"WhatsApp message sent to {args.to}."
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
    await outreach.record_sent(args.lead_id, "whatsapp", args.message, ctx.approval_id)
    return f"WhatsApp message sent to {args.to}."


# --- Email -----------------------------------------------------------------------------------------------------------


class EmailInput(BaseModel):
    to: EmailStr = Field(description="Business email address")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20_000, description="Plain-text email body, signed as Lets Automation")
    lead_id: int | None = None


async def _email_check(_ctx: ToolContext, args: EmailInput) -> None:
    founders_integration("Email sending")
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


async def _email(ctx: ToolContext, args: EmailInput) -> str:
    founders_integration("Email sending")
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
    await outreach.record_sent(args.lead_id, "email", f"Subject: {args.subject}\n\n{args.body}", ctx.approval_id)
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
