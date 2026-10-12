"""Login / logout / me."""

from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import SESSION_COOKIE, current_user
from app.config import get_settings
from app.db.session import get_db
from app.models import User
from app.services.auth import authenticate, create_session, end_session

router = APIRouter(prefix="/api/auth", tags=["auth"])

LOGIN_ATTEMPTS_PER_MIN = 10
_attempts: dict[str, deque[float]] = defaultdict(deque)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    role: str


def _out(u: User) -> UserOut:
    return UserOut(id=u.id, name=u.name, email=u.email, role=u.role.value)


def _rate_limited(key: str) -> bool:
    now, q = time.monotonic(), _attempts[key]
    while q and now - q[0] > 60:
        q.popleft()
    q.append(now)
    return len(q) > LOGIN_ATTEMPTS_PER_MIN


@router.post("/login", response_model=UserOut)
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)) -> UserOut:
    ip = request.client.host if request.client else "?"
    if _rate_limited(ip):
        raise HTTPException(status_code=429, detail="Too many login attempts. Wait a minute and try again.")
    user = await authenticate(db, body.email, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Wrong email or password.")
    token = await create_session(db, user)
    s = get_settings()
    response.set_cookie(SESSION_COOKIE, token, max_age=s.session_days * 86400, httponly=True,
                        samesite="lax", secure=s.is_production, path="/")  # fmt: skip
    return _out(user)


@router.post("/logout", status_code=204)
async def logout(response: Response, hq_session: str | None = Cookie(default=None), db: AsyncSession = Depends(get_db)) -> Response:
    await end_session(db, hq_session)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(current_user)) -> UserOut:
    return _out(user)
