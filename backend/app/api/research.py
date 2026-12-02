"""Deep research jobs (progress for the chat card)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.session import get_db
from app.models import ResearchJob, User
from app.services import research

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("")
async def list_jobs(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return [research.job_out(j) for j in (await db.execute(select(ResearchJob).order_by(ResearchJob.id.desc()).limit(30))).scalars()]


@router.get("/{job_id}")
async def get_job(job_id: int, _: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    job = await db.get(ResearchJob, job_id)
    if job is None:
        raise HTTPException(404, "Research not found.")
    return research.job_out(job)
