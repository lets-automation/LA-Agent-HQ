"""Company settings: name, mission, monthly budget, company-wide kill switch."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Company, User

router = APIRouter(prefix="/api/company", tags=["company"])


class CompanyOut(BaseModel):
    name: str
    mission: str
    monthly_budget_usd: float
    paused: bool


class CompanyPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    mission: str | None = Field(default=None, min_length=1, max_length=2000)
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=100_000)
    paused: bool | None = None


async def _company(db: AsyncSession) -> Company:
    return (await db.execute(select(Company))).scalars().one()


def _out(c: Company) -> CompanyOut:
    return CompanyOut(name=c.name, mission=c.mission, monthly_budget_usd=c.monthly_budget_usd, paused=c.paused)


@router.get("", response_model=CompanyOut)
async def get_company(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> CompanyOut:
    return _out(await _company(db))


@router.patch("", response_model=CompanyOut)
async def patch_company(body: CompanyPatch, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> CompanyOut:
    c = await _company(db)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(c, field, value.strip() if isinstance(value, str) else value)
    await db.commit()
    return _out(c)
