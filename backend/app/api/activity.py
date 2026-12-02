"""Live activity feed (SSE): agent runs, steps, approvals — as they happen."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db import tenancy
from app.db.session import get_db
from app.models import User
from app.runtime import events

router = APIRouter(prefix="/api/activity", tags=["activity"])

KEEPALIVE_S = 15


@router.get("/stream")
async def stream(request: Request, agent_id: int | None = None, _user: User = Depends(current_user),
                 db: AsyncSession = Depends(get_db)) -> StreamingResponse:  # fmt: skip
    """`data: {event}` lines until the browser disconnects. `agent_id` filters to one agent. Only events of the
    viewer's current company (system events without a company pass through)."""
    viewer_company = tenancy.current_company.get()
    await db.close()  # the login check is done: don't hold a pooled DB connection for hours of streaming

    async def gen() -> AsyncIterator[str]:
        async with events.subscribe() as queue:
            yield ": connected\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if agent_id is not None and event.get("agent_id") != agent_id:
                    continue
                if event.get("company_id") not in (None, viewer_company):
                    continue
                yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})  # fmt: skip
