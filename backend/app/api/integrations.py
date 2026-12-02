"""Incoming webhooks from outside services (no login: each is authenticated by its own token/signature).

WhatsApp replies:
- Generic: POST /api/integrations/whatsapp/inbound, `Authorization: Bearer WHATSAPP_INBOUND_TOKEN`,
  JSON {"from": "+91 98250 12345", "message": "...", "name": "optional", "id": "optional message id"}.
  For your own WhatsApp agent, Zapier/Make, Interakt/WATI-style forwarders, etc.
- Meta WhatsApp Cloud API: GET (verify with WHATSAPP_VERIFY_TOKEN) + POST (signed with WHATSAPP_APP_SECRET)
  at /api/integrations/whatsapp/meta.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.config import get_settings
from app.db import tenancy
from app.db.session import sessionmaker
from app.services import outreach


async def _board_message(phone: str, text: str) -> bool:
    """A message from a linked Board number → the Board chat channel (True = handled)."""
    from app.services import channels
    from app.services.leads import normalize_phone

    key = normalize_phone(phone)
    link = await channels.find_link("whatsapp", key) if key else None
    if link is None:
        return False
    # Answer the webhook now and chat in the background: a turn can take minutes, and a slow or failed webhook
    # makes WhatsApp deliver the message again (duplicate answers, duplicate AI cost).
    from app.runtime import queue

    async def reply() -> None:
        try:
            await channels.handle_whatsapp_from_board(link, text)
        except Exception:  # noqa: BLE001 — logged; the Board can resend
            log.exception("WhatsApp Board message failed")

    queue.spawn(reply())
    return True


async def _use_primary() -> None:
    """WhatsApp is configured in .env for the founder's own (primary) company."""
    async with sessionmaker()() as db:
        tenancy.set_company(await tenancy.primary_id(db))

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/integrations", tags=["integrations"])


class InboundIn(BaseModel):
    from_: str = Field(alias="from", min_length=6, max_length=40)
    message: str = Field(default="", max_length=8000)
    text: str = Field(default="", max_length=8000)  # alias some forwarders use
    name: str | None = Field(default=None, max_length=200)
    id: str | None = Field(default=None, max_length=200)


def _bearer_ok(header: str | None, expected: str) -> bool:
    if not expected or not header or not header.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(header[7:].strip().encode(), expected.encode())


@router.post("/whatsapp/inbound")
async def whatsapp_inbound(body: InboundIn, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    token = get_settings().whatsapp_inbound_token
    if not token:
        raise HTTPException(404, "Incoming WhatsApp isn't enabled (set WHATSAPP_INBOUND_TOKEN).")
    if not _bearer_ok(authorization, token):
        raise HTTPException(401, "Wrong or missing token.")
    await _use_primary()
    if await _board_message(body.from_, body.message or body.text):
        return {"ok": True, "board": True}
    try:
        res = await outreach.record_inbound(body.from_, body.message or body.text, name=body.name,
                                            external_id=f"wa:{body.id}" if body.id else None)  # fmt: skip
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, **res}


@router.get("/whatsapp/meta")
async def meta_verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
                      challenge: str = Query("", alias="hub.challenge")) -> PlainTextResponse:  # fmt: skip
    expected = get_settings().whatsapp_verify_token
    if mode == "subscribe" and expected and hmac.compare_digest(token.encode(), expected.encode()):
        return PlainTextResponse(challenge)
    raise HTTPException(403, "Verification failed.")


def _meta_text(msg: dict[str, Any]) -> str:
    kind = msg.get("type")
    if kind == "text":
        return str((msg.get("text") or {}).get("body") or "")
    if kind == "button":
        return str((msg.get("button") or {}).get("text") or "")
    if kind == "interactive":
        inter = msg.get("interactive") or {}
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return str(reply.get("title") or "")
    caption = (msg.get(kind) or {}).get("caption") if isinstance(msg.get(kind), dict) else None
    return f"[{kind or 'message'}]" + (f" {caption}" if caption else "")


@router.post("/whatsapp/meta")
async def meta_webhook(request: Request, x_hub_signature_256: str | None = Header(default=None)) -> dict[str, Any]:
    secret = get_settings().whatsapp_app_secret
    raw = await request.body()
    if not secret:
        raise HTTPException(404, "Meta WhatsApp webhook isn't enabled (set WHATSAPP_APP_SECRET).")
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not x_hub_signature_256 or not hmac.compare_digest(x_hub_signature_256.encode(), expected.encode()):
        raise HTTPException(401, "Bad signature.")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, "Not JSON.") from exc
    await _use_primary()
    handled = 0
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
            for msg in value.get("messages") or []:
                text = _meta_text(msg).strip()
                sender = str(msg.get("from") or "")
                if not text or not sender:
                    continue
                try:
                    if await _board_message("+" + sender, text):
                        handled += 1
                        continue
                    await outreach.record_inbound("+" + sender, text, name=names.get(sender), external_id=f"wa:{msg.get('id')}")
                    handled += 1
                except ValueError:
                    log.warning("ignored an inbound WhatsApp message without number/text")
    return {"ok": True, "handled": handled}  # always 200 once verified, so Meta doesn't retry forever
