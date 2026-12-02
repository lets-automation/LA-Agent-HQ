"""Settings → Plugins → Chat channels: link Slack / Discord / WhatsApp to the Board (Telegram has its own section)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user
from app.db.session import get_db
from app.models import ChannelLink, User
from app.services import channels
from app.services.leads import normalize_phone
from app.services.telegram import LINK_TTL_S, link_code

router = APIRouter(prefix="/api/channels", tags=["channels"])
Channel = Literal["slack", "discord", "whatsapp"]


@router.get("")
async def status(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    links = {link.channel: link for link in (await db.execute(select(ChannelLink).where(ChannelLink.user_id == admin.id))).scalars()}
    return {name: {"configured": adapter.enabled(), "linked": name in links, "external_id": links[name].external_id if name in links else None}
            for name, adapter in channels.ADAPTERS.items()}  # fmt: skip


class LinkIn(BaseModel):
    number: str | None = Field(default=None, max_length=40, description="WhatsApp: your own number with country code")


@router.post("/{channel}/link")
async def link(channel: Channel, body: LinkIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    adapter = channels.ADAPTERS[channel]
    if not adapter.enabled():
        need = {"slack": "SLACK_BOT_TOKEN and SLACK_APP_TOKEN", "discord": "DISCORD_BOT_TOKEN",
                "whatsapp": "WhatsApp sending (WHATSAPP_CLOUD_TOKEN or WHATSAPP_WEBHOOK_URL)"}[channel]  # fmt: skip
        raise HTTPException(400, f"{channel.title()} isn't set up yet: add {need} to .env and restart the api.")
    if channel == "whatsapp":
        key = normalize_phone(body.number or "")
        if not key or len(key) < 10:
            raise HTTPException(400, "Enter your WhatsApp number with country code, e.g. +91 98250 12345.")
        for old in (await db.execute(select(ChannelLink).where(ChannelLink.channel == "whatsapp",
                                                               (ChannelLink.user_id == admin.id) | (ChannelLink.external_id == key)))).scalars():  # fmt: skip
            await db.delete(old)
        await db.flush()
        db.add(ChannelLink(channel="whatsapp", external_id=key, reply_to=(body.number or "").strip(), user_id=admin.id))
        await db.commit()
        return {"linked": True, "instructions": "Linked. Messages from this number now go to your agents instead of the leads inbox."}
    code = link_code(admin.id)
    return {"linked": False, "code": code, "expires_in": LINK_TTL_S,
            "instructions": f"Open a direct message with the LA Agent HQ bot in {channel.title()} and send: link {code}"}  # fmt: skip


@router.delete("/{channel}/link")
async def unlink(channel: Channel, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    for row in (await db.execute(select(ChannelLink).where(ChannelLink.channel == channel, ChannelLink.user_id == admin.id))).scalars():
        await db.delete(row)
    await db.commit()
    return {"ok": True}
