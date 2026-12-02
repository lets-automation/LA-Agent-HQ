"""Settings → Plugins → Telegram: connect your Telegram chat to the bot, test it, disconnect."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user
from app.db.session import get_db
from app.models import TelegramLink, User
from app.services import telegram

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.get("")
async def status(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    link = (await db.execute(select(TelegramLink).where(TelegramLink.user_id == admin.id))).scalars().first()
    return {"configured": telegram.enabled(), "bot": await telegram.bot_username() if telegram.enabled() else None,
            "linked": link is not None, "username": link.username if link else None}  # fmt: skip


@router.post("/link")
async def link(admin: User = Depends(admin_user)) -> dict[str, Any]:
    if not telegram.enabled():
        raise HTTPException(400, "Telegram isn't set up yet: add TELEGRAM_BOT_TOKEN to .env (create a bot with @BotFather).")
    bot = await telegram.bot_username()
    if not bot:
        raise HTTPException(400, "Couldn't reach your Telegram bot. Check TELEGRAM_BOT_TOKEN.")
    code = telegram.link_code(admin.id)
    return {"url": f"https://t.me/{bot}?start={code}", "bot": bot, "expires_in": telegram.LINK_TTL_S}


@router.post("/test")
async def test(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    link = (await db.execute(select(TelegramLink).where(TelegramLink.user_id == admin.id))).scalars().first()
    if link is None:
        raise HTTPException(400, "Connect Telegram first.")
    try:
        await telegram.send(link.chat_id, "👋 Test from LA Agent HQ: notifications work.")
    except telegram.TelegramError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.delete("/link")
async def unlink(admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    for row in (await db.execute(select(TelegramLink).where(TelegramLink.user_id == admin.id))).scalars():
        await db.delete(row)
    await db.commit()
    return {"ok": True}
