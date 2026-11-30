"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenancy
from app.db.session import get_db
from app.models import Company, Role, User
from app.services.auth import user_for_token

SESSION_COOKIE = "hq_session"


COMPANY_COOKIE = "hq_company"


async def current_user(hq_session: str | None = Cookie(default=None), hq_company: str | None = Cookie(default=None),
                       db: AsyncSession = Depends(get_db)) -> User:  # fmt: skip
    """The logged-in user, or 401. Also sets the request's current company (cookie `hq_company`, else the primary
    one): every query in this request is then limited to that company's data (`db.tenancy`)."""
    user = await user_for_token(db, hq_session)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Please log in.")
    company_id = int(hq_company) if hq_company and hq_company.isdigit() else None
    if company_id is None or await db.get(Company, company_id) is None:
        company_id = await tenancy.primary_id(db)
    tenancy.set_company(company_id)
    return user


async def admin_user(user: User = Depends(current_user)) -> User:
    """The logged-in user, who must be an admin (the Board)."""
    if user.role != Role.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can do this.")
    return user
