"""Executes one queued Run: decide what the agent should work on, run the agent loop, record the result.

Cost-safe: if there is nothing to do (no unread inbox, no open assigned task, no duty), the run is `skipped` and
no model call is made.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.db import tenancy
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import (
    Agent,
    AgentStatus,
    InboxItem,
    InboxKind,
    Mission,
    Run,
    RunStatus,
    Task,
    TaskComment,
    TaskStatus,
)
from app.runtime import events, recovery
from app.runtime.agent_loop import run_loop
from app.runtime.context import build_system
from app.runtime.queue import commit_and_wake, enqueue_run
from app.services import mcp as mcp_svc
from app.services import memory, missions
from app.services import skills as skills_svc
from app.services import tasks as task_svc
from app.services.agents import roster_text
from app.services.board import post_to_board
from app.services.quality import _read_only_tools as read_only_tools
from app.tools.base import ToolContext, granted, tools_for

log = logging.getLogger(__name__)

WORKABLE = (TaskStatus.todo, TaskStatus.in_progress)


async def _focus_task(db: Any, agent: Agent, items: list[InboxItem], trigger: str, run: Run) -> Task | None:
    """The one task this run works on: explicit, newest unread assignment, or (heartbeat) oldest open task."""
    if run.task_id:
        return await db.get(Task, run.task_id)
    for item in items:
        if item.kind == InboxKind.task_assigned and item.ref_id:
            task = await db.get(Task, item.ref_id)
            if task is not None and task.assignee_agent_id == agent.id and task.status in (*WORKABLE, TaskStatus.backlog):
                return task
    if trigger in ("heartbeat", "manual"):
        q = select(Task).where(Task.assignee_agent_id == agent.id, Task.status.in_(WORKABLE)).order_by(Task.id).limit(1)
        return (await db.execute(q)).scalars().first()
    return None


async def _task_brief(db: Any, task: Task) -> str:
    chain = await task_svc.goal_chain(db, task.goal_id)
    chain_text = " → ".join(f"{c['kind'].title()}: {c['title']}" for c in chain)
    comments = (await db.execute(select(TaskComment).where(TaskComment.task_id == task.id).order_by(TaskComment.id.desc()).limit(10))).scalars().all()
    names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    comment_text = "\n".join(
        f"- {names.get(c.author_id, 'agent') if c.author_type == 'agent' else 'The Board'}: {c.body}" for c in reversed(comments)
    )
    due = f" · due {task.due_at:%d %b %Y}" if task.due_at else ""
    return (
        f"Task #{task.id}: {task.title}\nPriority: {task.priority.value}{due} · requested by "
        f"{await task_svc.actor_name(db, task.created_by)}\nGoal chain: {chain_text}\n\nDescription:\n{task.description or '(none)'}"
        + (f"\n\nComments so far:\n{comment_text}" if comment_text else "")
        + (f"\n\nPrevious result: {task.result_summary}" if task.result_summary else "")
        + await missions.step_context(db, task)
    )


def _work_prompt(task_brief: str | None, task_id: int | None, other_items: list[InboxItem], duty: str) -> str:
    parts: list[str] = []
    if duty:
        parts.append(f"Scheduled duty:\n{duty}")
    if task_brief:
        parts.append(
            "You have a task to do now.\n\n" + task_brief + "\n\n"
            f"Do the work with your tools. Save substantial output with save_deliverable (task_id {task_id}). When finished, "
            f"call task_update(task_id={task_id}, status=\"review\", result_summary=…) with 2–4 sentences. If you are blocked, "
            "set status \"blocked\" and explain with task_comment."
        )
    if other_items:
        listing = "\n".join(f"- [{i.kind.value}{f' #{i.ref_id}' if i.ref_id else ''}] {i.body}" for i in other_items)
        parts.append(
            "New items in your inbox:\n" + listing + "\n\n"
            "Handle them: review finished work (accept with task_update status \"done\", or comment what to fix), answer "
            "questions, and follow up. When every task for a Board request is done, report to the Board with "
            "report_to_board (attach the deliverable ids from task_list)."
        )
    parts.append("Finish with a one-paragraph summary of what you did.")
    return "\n\n---\n\n".join(parts)


async def execute_run(run_id: int) -> None:
    async with sessionmaker()() as db:
        run = await db.get(Run, run_id, execution_options={"all_companies": True})
        if run is None or run.status != RunStatus.queued:
            return
        tenancy.set_company(run.company_id)  # the rest of this run only sees its own company
        agent = await db.get(Agent, run.agent_id)
        company = await tenancy.current_row(db)
        if agent is None or agent.status != AgentStatus.active or (company and company.paused):
            run.status, run.finished_at = RunStatus.skipped, utcnow()
            run.summary = "Skipped: agent or company paused."
            await db.commit()
            return
        mission = None
        if run.trigger == "mission":  # the Chief combines a finished mission's results
            mid = run.note.partition(":")[2]
            mission = await db.get(Mission, int(mid)) if mid.isdigit() else None
            if mission is None or mission.status != "synthesizing":
                run.status, run.finished_at, run.summary = RunStatus.skipped, utcnow(), "Mission already finished."
                await db.commit()
                return
        items = [] if mission else list((await db.execute(select(InboxItem).where(InboxItem.agent_id == agent.id, InboxItem.read.is_(False))
                                                          .order_by(InboxItem.id))).scalars())  # fmt: skip
        focus = None if mission else await _focus_task(db, agent, items, run.trigger, run)
        # Other assignments stay unread: one task per run, the next run picks them up.
        others = [i for i in items if i.kind != InboxKind.task_assigned]
        duty = run.note if run.trigger == "duty" else ""
        if focus is None and not others and not duty and mission is None:
            run.status, run.finished_at, run.summary = RunStatus.skipped, utcnow(), "Nothing to do."
            for i in items:  # stale assignment notices (task already done/reassigned)
                i.read = True
            await db.commit()
            return

        consumed: list[int] = []  # inbox items this run takes; put back if it fails (so the retry sees them)
        for i in items:
            if i.kind != InboxKind.task_assigned or (focus is not None and i.ref_id == focus.id):
                i.read = True
                consumed.append(i.id)
        if focus is not None:
            run.task_id = focus.id
            if focus.status in (TaskStatus.todo, TaskStatus.backlog):
                focus.status = TaskStatus.in_progress
        # Report back into the chat the work came from.
        if run.conversation_id is None:
            related = [focus.id] if focus else [i.ref_id for i in others if i.ref_id]
            for tid in related:
                t = await db.get(Task, tid)
                if t is not None and t.conversation_id:
                    run.conversation_id = t.conversation_id
                    break
        run.inbox_ids = consumed
        run.status, run.started_at = RunStatus.running, utcnow()
        agent.last_run_at = run.started_at
        brief = await _task_brief(db, focus) if focus else None
        prompt = _work_prompt(brief, focus.id if focus else None, others, duty)
        mission_id = None
        if mission is not None:
            prompt = missions.synthesis_prompt(mission, await missions.results_text(db, mission))
            run.conversation_id, mission_id = mission.conversation_id, mission.id
        system = build_system(agent, company, [await roster_text(db, agent.id), await skills_svc.context_for(db, agent), await memory.context_for(agent.id)])
        agent_id, agent_name, model, allowed = agent.id, agent.name, agent.model, granted(agent)
        mcp_allowed = list(agent.tools or [])
        task_id, conversation_id, trigger = run.task_id, run.conversation_id, run.trigger
        await db.commit()

    await events.publish({"type": "run_started", "run_id": run_id, "agent_id": agent_id, "agent": agent_name,
                          "trigger": trigger, "task_id": task_id})  # fmt: skip

    async def emit(event: dict[str, Any]) -> None:
        if event["type"] in ("step", "card", "board_message"):
            await events.publish({**event, "type": f"run_{event['type']}", "run_id": run_id, "agent_id": agent_id, "agent": agent_name})

    ctx = ToolContext(agent_id=agent_id, run_id=run_id, task_id=task_id, conversation_id=conversation_id, emit=emit)
    result = await run_loop(ctx, model=model, system=system, messages=[{"role": "user", "content": prompt}],
                            tools=(read_only_tools(allowed, model) if mission_id else tools_for(allowed, model) + await mcp_svc.agent_tool_defs(mcp_allowed)),
                            purpose=trigger)  # fmt: skip

    async with sessionmaker()() as db:
        run = await db.get(Run, run_id)
        assert run is not None
        run.steps_json, run.cost_usd, run.summary = result.steps, round(result.cost_usd, 6), result.text[:4000]
        run.error, run.finished_at = result.error, utcnow()
        run.status = RunStatus.failed if result.error and result.stop in ("error", "timeout") else RunStatus.succeeded
        needs_attention, retry_note = False, ""
        if run.status == RunStatus.failed and trigger != "chat":  # self-healing: retry later, or flag it for the Board
            retry_note = recovery.plan_retry(run, result.retryable)
            if not retry_note and not result.refused:  # budget/kill switch: the budget alert already says so
                needs_attention = True
                retry_note = "This needs the Board's attention (see Activity → Needs attention)."
            await recovery.restore_inbox(db, run)
        if task_id is not None:
            task = await db.get(Task, task_id)
            if task is not None and task.status == TaskStatus.in_progress:
                if run.status == RunStatus.failed:
                    await task_svc.add_comment(db, task, author_type="agent", author_id=agent_id,
                                               body=f"My run failed: {result.error}. {retry_note}".strip())  # fmt: skip
                elif result.text:  # the agent forgot task_update: file its answer as the result
                    await task_svc.set_status(db, task, TaskStatus.review, result_summary=result.text[:4000], actor_agent_id=agent_id)
        if mission_id is not None:  # post the combined answer into the chat the mission came from
            m = await db.get(Mission, mission_id)
            chief = await db.get(Agent, agent_id)
            if m is not None and chief is not None and m.status == "synthesizing" and run.retry_at is None:  # (a retry is pending)
                await missions.finish(db, m, result.text, result.error)
                await post_to_board(db, chief, m.final_output, conversation_id=m.conversation_id, run_id=run_id,
                                    cards=[{"kind": "mission", "mission_id": m.id, "title": m.title}])  # fmt: skip
        status = run.status
        await commit_and_wake(db)
        more = (await db.execute(select(InboxItem.id).where(InboxItem.agent_id == agent_id, InboxItem.read.is_(False)).limit(1))).first()

    await events.publish({"type": "run_finished", "run_id": run_id, "agent_id": agent_id, "agent": agent_name,
                          "status": status.value, "cost_usd": result.cost_usd, "summary": result.text[:300], "error": result.error})  # fmt: skip
    if needs_attention:
        from app.services import alerts

        await alerts.fire(f"run_failed:{run_id}", kind="run", level="warning", title=f"{agent_name}'s work needs attention",
                          body=f"A {trigger} run failed and won't be retried: {result.error}", link="/activity")  # fmt: skip
    if more is not None and status != RunStatus.failed:  # after a failure the retry (or next heartbeat) picks them up
        await enqueue_run(agent_id, "inbox")

