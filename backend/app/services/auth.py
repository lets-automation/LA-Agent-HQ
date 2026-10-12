"""Passwords (bcrypt) and server-side sessions."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import bcrypt
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import utcnow
from app.models import Role, User, UserSession

MIN_PASSWORD_LEN = 10


def hash_password(password: str) -> str:
    """bcrypt hash (passwords > 72 bytes are pre-hashed so they aren't silently truncated)."""
    pw = password.encode()
    if len(pw) > 72:
        pw = hashlib.sha256(pw).hexdigest().encode()
    return bcrypt.hashpw(pw, bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    pw = password.encode()
    if len(pw) > 72:
        pw = hashlib.sha256(pw).hexdigest().encode()
    try:
        return bcrypt.checkpw(pw, password_hash.encode())
    except ValueError:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def authenticate(db: AsyncSession, email: str, password: str) -> User | None:
    """Active user matching email + password, else None (constant-ish time)."""
    user = (await db.execute(select(User).where(User.email == email.strip().lower()))).scalar_one_or_none()
    if user is None:
        verify_password(password, "$2b$12$" + "a" * 53)  # equalise timing for unknown emails
        return None
    if not user.active or not verify_password(password, user.password_hash):
        return None
    return user


async def create_session(db: AsyncSession, user: User) -> str:
    """Create a session row and return the raw token for the cookie."""
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=_token_hash(token), user_id=user.id,
                       expires_at=utcnow() + timedelta(days=get_settings().session_days)))  # fmt: skip
    await db.execute(delete(UserSession).where(UserSession.expires_at < utcnow()))  # housekeeping
    await db.commit()
    return token


async def user_for_token(db: AsyncSession, token: str | None) -> User | None:
    """Resolve a cookie token to its active user (None if missing/expired/inactive)."""
    if not token:
        return None
    row = (
        await db.execute(
            select(User)
            .join(UserSession, UserSession.user_id == User.id)
            .where(UserSession.token_hash == _token_hash(token), UserSession.expires_at > utcnow(), User.active.is_(True))
        )
    ).scalar_one_or_none()
    return row


async def end_session(db: AsyncSession, token: str | None) -> None:
    if token:
        await db.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))
        await db.commit()


async def add_user(db: AsyncSession, name: str, email: str, password: str, role: Role = Role.staff) -> User:
    """Create a user; enforces unique email, password length and the MAX_USERS cap."""
    email = email.strip().lower()
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
    if (await db.execute(select(User).where(User.email == email))).scalar_one_or_none():
        raise ValueError(f"User {email} already exists.")
    active = (await db.execute(select(func.count()).select_from(User).where(User.active.is_(True)))).scalar_one()
    cap = get_settings().max_users
    if active >= cap:
        raise ValueError(f"Already {active} active users (MAX_USERS={cap}). Deactivate one first.")
    user = User(name=name.strip(), email=email, role=role, password_hash=hash_password(password))
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user
