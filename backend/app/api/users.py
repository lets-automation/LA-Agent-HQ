"""Users (admin only): the founder + up to 3 staff. No public sign-up."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user
from app.config import get_settings
from app.db.session import get_db
from app.models import Role, User, UserSession
from app.services.auth import MIN_PASSWORD_LEN, add_user, hash_password

router = APIRouter(prefix="/api/users", tags=["users"])


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=MIN_PASSWORD_LEN, max_length=200)
    role: Role = Role.staff


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    role: Role | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=MIN_PASSWORD_LEN, max_length=200)


def _out(u: User) -> dict[str, Any]:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role.value, "active": u.active,
            "created_at": u.created_at.isoformat() if u.created_at else None}  # fmt: skip


@router.get("")
async def list_users(_admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    return {"users": [_out(u) for u in users], "max_users": get_settings().max_users}


@router.post("", status_code=201)
async def create_user(body: UserIn, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        user = await add_user(db, body.name, body.email, body.password, body.role)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _out(user)


@router.patch("/{user_id}")
async def update_user(user_id: int, body: UserPatch, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    if user.id == admin.id and (body.active is False or body.role == Role.staff):
        raise HTTPException(400, "You can't deactivate or demote yourself.")
    if body.active is True and not user.active:
        active = (await db.execute(select(func.count()).select_from(User).where(User.active.is_(True)))).scalar_one()
        if active >= get_settings().max_users:
            raise HTTPException(400, f"Already {active} active users (MAX_USERS={get_settings().max_users}).")
    if body.name is not None:
        user.name = body.name.strip()
    if body.role is not None:
        user.role = body.role
    if body.password is not None:
        user.password_hash = hash_password(body.password)
    if body.active is not None:
        user.active = body.active
    if body.active is False or body.password is not None:  # sign them out everywhere
        await db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    await db.commit()
    return _out(user)
