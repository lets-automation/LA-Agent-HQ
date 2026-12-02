"""The external-action gate: agents submit, the Board approves (optionally editing) or rejects, approval performs."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import Agent, Approval, ApprovalStatus, InboxKind
from app.runtime import events
from app.services.agents import notify
from app.tools.base import REGISTRY, Tool, ToolContext, ToolError

log = logging.getLogger(__name__)


class ApprovalError(ValueError):
    """User-facing message."""


async def submit(ctx: ToolContext, tool: Tool, args: BaseModel) -> Approval:
    """Store an external action for the Board and show it as a chat card (if the run is attached to a chat)."""
    async with sessionmaker()() as db:
        agent = await db.get(Agent, ctx.agent_id)
        approval = Approval(
            agent_id=ctx.agent_id, run_id=ctx.run_id, task_id=ctx.task_id, conversation_id=ctx.conversation_id,
            action_type=tool.name, payload_json=args.model_dump(mode="json"), preview=tool.preview(args) or tool.status(args),
        )  # fmt: skip
        db.add(approval)
        await db.commit()
    await ctx.card({"kind": "approval", "approval_id": approval.id, "title": approval.preview[:120]})
    await events.publish({"type": "approval_created", "approval_id": approval.id, "agent_id": ctx.agent_id,
                          "agent": agent.name if agent else None, "action_type": tool.name, "preview": approval.preview[:300]})  # fmt: skip
    return approval


async def _claim(db: AsyncSession, approval: Approval, to: ApprovalStatus) -> None:
    """Atomically move a pending approval to `to`; a second, concurrent decision (double-click, web + Telegram at once)
    finds it already taken. Committed at once so other requests see the claim before the action is performed."""
    res = await db.execute(update(Approval).where(Approval.id == approval.id, Approval.status == ApprovalStatus.pending)
                           .values(status=to, decided_at=utcnow()).execution_options(synchronize_session=False))  # fmt: skip
    if res.rowcount != 1:
        await db.refresh(approval)
        raise ApprovalError(f"This action was already {approval.status.value}.")
    await db.commit()
    await db.refresh(approval)


async def approve(db: AsyncSession, approval: Approval, *, user_id: int, edits: dict[str, Any] | None = None, comment: str = "") -> Approval:
    """Perform the (optionally edited) action now and tell the agent the outcome. Caller commits (and wakes)."""
    if approval.status != ApprovalStatus.pending:
        raise ApprovalError(f"This action was already {approval.status.value}.")
    tool = REGISTRY.get(approval.action_type)
    if tool is None:
        from app.services import mcp as mcp_svc  # local: mcp imports the tool registry too

        found = await mcp_svc.find(approval.action_type)
        tool = mcp_svc.make_tool(*found) if found else None
    if tool is None:
        raise ApprovalError(f"Unknown action {approval.action_type} (was the connected app removed?).")
    try:
        args = tool.input_model.model_validate({**approval.payload_json, **(edits or {})})
    except ValidationError as exc:
        raise ApprovalError("The edited action isn't valid: " + "; ".join(e["msg"] for e in exc.errors())) from exc
    await _claim(db, approval, ApprovalStatus.executing)  # from here on, no one else can perform it
    approval.payload_json, approval.preview = args.model_dump(mode="json"), tool.preview(args) or approval.preview
    approval.decided_by, approval.decided_at, approval.comment = user_id, utcnow(), comment.strip()
    ctx = ToolContext(agent_id=approval.agent_id or 0, run_id=approval.run_id, task_id=approval.task_id,
                      conversation_id=approval.conversation_id, approval_id=approval.id)  # fmt: skip
    try:
        approval.result = (await tool.handler(ctx, args))[:4000]
        approval.status = ApprovalStatus.executed
    except ToolError as exc:
        approval.result, approval.status = str(exc), ApprovalStatus.failed
    except Exception:  # noqa: BLE001 — a broken integration must not lose the approval
        log.exception("approved action %s failed", approval.id)
        approval.result, approval.status = "The action failed due to an internal error.", ApprovalStatus.failed
    if approval.agent_id:
        verb = "was approved and done" if approval.status == ApprovalStatus.executed else "was approved but FAILED"
        note = f" Board comment: {approval.comment}" if approval.comment else ""
        await notify(db, approval.agent_id, InboxKind.approval_result,
                     f"Your request #{approval.id} ({approval.preview[:200]}) {verb}: {approval.result}.{note}", ref_id=approval.id)  # fmt: skip
    return approval


async def reject(db: AsyncSession, approval: Approval, *, user_id: int, comment: str = "") -> Approval:
    """Reject and tell the agent why. Caller commits (and wakes)."""
    if approval.status != ApprovalStatus.pending:
        raise ApprovalError(f"This action was already {approval.status.value}.")
    await _claim(db, approval, ApprovalStatus.rejected)
    approval.decided_by, approval.decided_at, approval.comment = user_id, utcnow(), comment.strip()
    if approval.agent_id:
        why = f" Reason: {approval.comment}" if approval.comment else ""
        await notify(db, approval.agent_id, InboxKind.approval_result,
                     f"Your request #{approval.id} ({approval.preview[:200]}) was rejected by the Board.{why}", ref_id=approval.id)  # fmt: skip
    return approval
