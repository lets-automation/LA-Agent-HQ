"""Multi-company (Phase 9): every company-owned row has `company_id`, and every ORM query is filtered to the
*current company* automatically.

- `current_company` (a ContextVar) is set per request (`api.deps.current_user`, from the `hq_company` cookie), per
  agent run / chat turn / check (from the agent's company), and per company in each scheduler pass.
- `do_orm_execute` adds `WHERE company_id = <current>` (via `with_loader_criteria`) to every SELECT / UPDATE /
  DELETE that touches a `CompanyScoped` model. When no company is set (system code: the scheduler loop, the
  worker before it knows the run's company, webhooks before they resolve their target), queries are not filtered.
  Such code must set the company before doing company work.
- New scoped rows get `company_id` = the current company, else the primary company (the first one, which is the
  founder's own; it is the only one allowed to use the subscription engines).
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar, Token
from typing import Any

from sqlalchemy import ForeignKey, event, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, ORMExecuteState, Session, declared_attr, mapped_column, with_loader_criteria

current_company: ContextVar[int | None] = ContextVar("current_company", default=None)
_primary_id: int | None = None


def remember_primary(company_id: int | None) -> None:
    """Called when the primary company is known/created (seed, startup, tests)."""
    global _primary_id
    _primary_id = company_id


def is_primary_id(company_id: int | None) -> bool:
    """Sync check (uses the cached primary id; unknown -> treat as primary, i.e. single-company installs)."""
    return _primary_id is None or company_id is None or company_id == _primary_id


def _default_company_id() -> int | None:
    return current_company.get() or _primary_id


class CompanyScoped:
    """Mixin: the row belongs to one company (deleted with it)."""

    @declared_attr
    def company_id(cls) -> Mapped[int]:  # noqa: N805
        return mapped_column(ForeignKey("company.id", ondelete="CASCADE"), index=True, default=_default_company_id)


def set_company(company_id: int | None) -> Token[int | None]:
    return current_company.set(company_id)


@contextlib.contextmanager
def use_company(company_id: int | None) -> Iterator[None]:
    token = current_company.set(company_id)
    try:
        yield
    finally:
        current_company.reset(token)


@event.listens_for(Session, "do_orm_execute")
def _scope_to_company(state: ORMExecuteState) -> None:
    cid = current_company.get()
    if cid is None or state.is_column_load or state.is_relationship_load or state.execution_options.get("all_companies"):
        return
    if state.is_select or state.is_update or state.is_delete:
        state.statement = state.statement.options(
            with_loader_criteria(CompanyScoped, lambda cls: cls.company_id == cid, include_aliases=True)
        )


async def primary_id(db: AsyncSession) -> int | None:
    """The founder's own company (the first one created)."""
    global _primary_id
    if _primary_id is None:
        from app.models import Company

        _primary_id = (await db.execute(select(func.min(Company.id)))).scalar()
    return _primary_id


async def current_id(db: AsyncSession) -> int | None:
    return current_company.get() or await primary_id(db)


async def current_row(db: AsyncSession) -> Any:
    """The current company's row (the primary one when none is set)."""
    from app.models import Company

    cid = await current_id(db)
    return await db.get(Company, cid) if cid is not None else None


async def is_primary(db: AsyncSession, company_id: int | None = None) -> bool:
    cid = company_id if company_id is not None else await current_id(db)
    return cid is not None and cid == await primary_id(db)
