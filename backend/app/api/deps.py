"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models import Role, User
from app.services.auth import user_for_token

SESSION_COOKIE = "hq_session"


async def current_user(hq_session: str | None = Cookie(default=None), db: AsyncSession = Depends(get_db)) -> User:
    """The logged-in user, or 401."""
    user = await user_for_token(db, hq_session)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Please log in.")
    return user


async def admin_user(user: User = Depends(current_user)) -> User:
    """The logged-in user, who must be an admin (the Board)."""
    if user.role != Role.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can do this.")
    return user
