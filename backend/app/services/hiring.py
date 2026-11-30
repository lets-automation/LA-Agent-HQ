"""Hire proposals: an agent (or a human) proposes, the Board approves/edits/rejects, approval creates the agent."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import utcnow
from app.models import Agent, HireRequest, HireStatus, InboxKind
from app.services.agents import AgentRuleError, AgentSpec, create_agent, notify, validate_spec


async def propose(
    db: AsyncSession,
    spec: AgentSpec,
    reason: str,
    *,
    proposed_by_agent_id: int | None,
    conversation_id: int | None = None,
) -> HireRequest:
    """Validate and store a hire proposal (auto-approved when AUTO_APPROVE_HIRES=true). Caller commits."""
    checked = await validate_spec(db, spec)
    hire = HireRequest(
        proposed_by_agent_id=proposed_by_agent_id,
        spec_json=checked.model_dump(),
        reason=reason.strip(),
        conversation_id=conversation_id,
    )
    db.add(hire)
    await db.flush()
    if get_settings().auto_approve_hires:
        await approve(db, hire, user_id=None, comment="Auto-approved (AUTO_APPROVE_HIRES=true).")
    return hire


async def approve(
    db: AsyncSession, hire: HireRequest, *, user_id: int | None, edits: dict[str, Any] | None = None, comment: str = ""
) -> Agent:
    """Create the agent from the (optionally edited) spec, onboard it, and tell the proposer. Caller commits."""
    if hire.status != HireStatus.pending:
        raise AgentRuleError(f"This hire was already {hire.status.value}.")
    spec = AgentSpec.model_validate({**hire.spec_json, **(edits or {})})
    agent = await create_agent(db, spec, created_by=f"agent:{hire.proposed_by_agent_id}" if hire.proposed_by_agent_id else f"human:{user_id}")
    hire.spec_json = spec.model_dump() | {"model": agent.model}
    hire.status, hire.agent_id = HireStatus.approved, agent.id
    hire.decided_by, hire.decided_at, hire.comment = user_id, utcnow(), comment.strip()
    await notify(db, agent.id, InboxKind.message, (
        f"Welcome to Lets Automation, {agent.name}! You were hired because: {hire.reason or 'n/a'}. "
        "Read your instructions, check your tasks (task_list), and introduce yourself to your manager with a short "
        "comment on your first task when one arrives."
    ), ref_id=hire.id)  # fmt: skip
    if hire.proposed_by_agent_id:
        note = f" Board comment: {hire.comment}" if hire.comment else ""
        await notify(db, hire.proposed_by_agent_id, InboxKind.approval_result,
                     f"Hire approved: {agent.name} ({agent.title}) has joined.{note}", ref_id=hire.id)  # fmt: skip
    from app.services import missions  # local: missions -> tasks -> agents

    await missions.on_hire_decided(db, hire, agent)
    return agent


async def reject(db: AsyncSession, hire: HireRequest, *, user_id: int, comment: str = "") -> None:
    """Reject a pending hire and tell the proposer why. Caller commits."""
    if hire.status != HireStatus.pending:
        raise AgentRuleError(f"This hire was already {hire.status.value}.")
    hire.status, hire.decided_by, hire.decided_at, hire.comment = HireStatus.rejected, user_id, utcnow(), comment.strip()
    if hire.proposed_by_agent_id:
        why = f" Reason: {hire.comment}" if hire.comment else ""
        await notify(db, hire.proposed_by_agent_id, InboxKind.approval_result,
                     f"Hire rejected: {hire.spec_json.get('name')}.{why}", ref_id=hire.id)  # fmt: skip
    from app.services import missions

    await missions.on_hire_decided(db, hire, None)
