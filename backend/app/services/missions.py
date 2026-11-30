"""Missions: one request from the Board → a plan of steps → specialists working in parallel / in order → one
combined answer from the Chief, posted back into the chat.

- `start` (tool `mission_start`, Chief only): creates the steps as tasks. Steps with no dependencies start at once
  (in parallel, one run per agent); others wait in the backlog until the steps they depend on are finished.
  A step can wait for a pending hire: when the Board approves it, the new agent gets the step automatically.
- `advance` (called whenever a mission step changes status): starts steps whose dependencies are finished (their
  results are in the brief), and when nothing is left to do queues the Chief's `mission` run, which combines all
  results into `Mission.final_output` and posts it to the mission's chat (`runtime/runner.py`).
- A step counts as finished at `review` or `done` (the specialist delivered); `blocked` steps don't stop the rest:
  the Chief's final answer says what's missing.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import Agent, AgentStatus, HireRequest, HireStatus, InboxKind, Mission, Task, TaskPriority, TaskStatus
from app.services import tasks as task_svc
from app.services.agents import notify

log = logging.getLogger(__name__)

FINISHED = (TaskStatus.review, TaskStatus.done)
ACTIVE = (TaskStatus.todo, TaskStatus.in_progress)
MAX_STEPS = 12
RESULT_IN_BRIEF = 4000


class MissionError(ValueError):
    """Plain-language problem with a plan (returned to the Chief)."""


async def _agent_named(db: AsyncSession, name: str) -> Agent | None:
    return (await db.execute(select(Agent).where(Agent.name == name.strip()))).scalars().first()


async def start(db: AsyncSession, *, lead: Agent, title: str, brief: str, steps: list[dict[str, Any]],
                conversation_id: int | None, created_by: str) -> tuple[Mission, list[Task]]:  # fmt: skip
    """Create the mission and its steps; start the ones that can start now. Caller commits with commit_and_wake."""
    if not 1 <= len(steps) <= MAX_STEPS:
        raise MissionError(f"A mission needs 1 to {MAX_STEPS} steps.")
    resolved: list[tuple[Agent | None, HireRequest | None]] = []
    for i, step in enumerate(steps, 1):
        agent, hire = None, None
        if step.get("hire_request_id"):
            hire = await db.get(HireRequest, int(step["hire_request_id"]))
            if hire is None or hire.status == HireStatus.rejected:
                raise MissionError(f"Step {i}: hire request #{step['hire_request_id']} doesn't exist or was rejected.")
            if hire.status == HireStatus.approved and hire.agent_id:
                agent, hire = await db.get(Agent, hire.agent_id), None
        elif step.get("agent"):
            agent = await _agent_named(db, str(step["agent"]))
            if agent is None or agent.status == AgentStatus.terminated:
                raise MissionError(f"Step {i}: there's no agent called {step['agent']!r}. Check the team, or propose a hire "
                                   "first (hire_agent) and pass its hire_request_id.")  # fmt: skip
        else:
            raise MissionError(f"Step {i}: name the agent who does it (or a hire_request_id).")
        for dep in step.get("depends_on") or []:
            if not isinstance(dep, int) or not 1 <= dep < i:
                raise MissionError(f"Step {i}: depends_on can only point to earlier steps (1..{i - 1}).")
        resolved.append((agent, hire))

    mission = Mission(title=title.strip()[:200], brief=brief.strip(), status="running", lead_agent_id=lead.id,
                      conversation_id=conversation_id, created_by=created_by)  # fmt: skip
    db.add(mission)
    await db.flush()
    created: list[Task] = []
    for i, (step, (agent, hire)) in enumerate(zip(steps, resolved, strict=True), 1):
        task = await task_svc.create_task(
            db, title=f"[{mission.title[:60]}] {step.get('title') or f'Step {i}'}"[:300], created_by=f"agent:{lead.id}",
            description=str(step.get("description") or "").strip(), priority=TaskPriority.high, conversation_id=conversation_id,
        )  # fmt: skip
        task.mission_id = mission.id
        task.depends_on = [created[d - 1].id for d in step.get("depends_on") or []]
        task.assignee_agent_id = agent.id if agent else None
        task.waiting_hire_id = hire.id if hire else None
        created.append(task)
    await db.flush()
    await advance(db, mission.id)
    return mission, created


async def _start_step(db: AsyncSession, task: Task) -> None:
    task.status = TaskStatus.todo
    await notify(db, task.assignee_agent_id, InboxKind.task_assigned,  # type: ignore[arg-type]
                 f"Mission step for you: task #{task.id} \"{task.title}\". The brief includes the mission and your teammates' "
                 "results so far.", ref_id=task.id)  # fmt: skip


async def advance(db: AsyncSession, mission_id: int) -> str:
    """Start whatever can start; queue the Chief's final combine when nothing is left. Returns the mission status."""
    mission = await db.get(Mission, mission_id)
    if mission is None or mission.status != "running":
        return mission.status if mission else "missing"
    steps = list((await db.execute(select(Task).where(Task.mission_id == mission_id).order_by(Task.id))).scalars())
    status = {t.id: t.status for t in steps}
    for t in steps:
        if (t.status == TaskStatus.backlog and t.assignee_agent_id and not t.waiting_hire_id
                and all(status.get(d) in FINISHED for d in t.depends_on or [])):  # fmt: skip
            await _start_step(db, t)
            status[t.id] = TaskStatus.todo
    by_id = {t.id: t for t in steps}
    doomed: dict[int, bool] = {}

    def is_doomed(t: Task) -> bool:
        """A waiting step that can never start (a step it needs is blocked, or nobody can do it)."""
        if t.id not in doomed:
            doomed[t.id] = False  # (dependencies only point backwards, so no cycles)
            if status[t.id] == TaskStatus.blocked:
                doomed[t.id] = True
            elif status[t.id] == TaskStatus.backlog:
                if not t.assignee_agent_id and not t.waiting_hire_id:
                    doomed[t.id] = True
                else:
                    doomed[t.id] = any(d in by_id and is_doomed(by_id[d]) for d in t.depends_on or [])
        return doomed[t.id]

    can_progress = any(status[t.id] in ACTIVE or (status[t.id] == TaskStatus.backlog and not is_doomed(t)) for t in steps)
    if not can_progress:
        mission.status = "synthesizing"
        db.info.setdefault("missions", set()).add(mission.id)  # commit_and_wake queues the Chief's combine run
    return mission.status


async def on_step_status(db: AsyncSession, task: Task) -> None:
    """Called by tasks.set_status for mission steps."""
    if task.mission_id:
        await advance(db, task.mission_id)


async def on_hire_decided(db: AsyncSession, hire: HireRequest, agent: Agent | None) -> None:
    """Hire approved → its waiting steps go to the new agent; rejected → those steps are blocked."""
    waiting = list((await db.execute(select(Task).where(Task.waiting_hire_id == hire.id))).scalars())
    for t in waiting:
        t.waiting_hire_id = None
        if agent is not None:
            t.assignee_agent_id = agent.id
        else:
            t.status, t.result_summary = TaskStatus.blocked, "The Board rejected the hire this step was waiting for."
    for mission_id in {t.mission_id for t in waiting if t.mission_id}:
        await advance(db, mission_id)


async def results_text(db: AsyncSession, mission: Mission, *, only: list[int] | None = None) -> str:
    """Steps with assignee, status and results (for the final combine, and for dependent steps' briefs)."""
    steps = list((await db.execute(select(Task).where(Task.mission_id == mission.id).order_by(Task.id))).scalars())
    names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    out = []
    for n, t in enumerate(steps, 1):
        if only is not None and t.id not in only:
            continue
        result = (t.result_summary or "").strip()
        if len(result) > RESULT_IN_BRIEF:
            result = result[:RESULT_IN_BRIEF] + " … (full result on the task)"
        out.append(f"### Step {n}: {t.title} — {names.get(t.assignee_agent_id or 0, 'unassigned')} ({t.status.value})\n{result or '(no result)'}")
    return "\n\n".join(out)


async def step_context(db: AsyncSession, task: Task) -> str:
    """Mission context for a step's brief: the request, the plan, and finished dependencies' results."""
    mission = await db.get(Mission, task.mission_id) if task.mission_id else None
    if mission is None:
        return ""
    steps = list((await db.execute(select(Task).where(Task.mission_id == mission.id).order_by(Task.id))).scalars())
    names = {a.id: a.name for a in (await db.execute(select(Agent))).scalars()}
    plan = "\n".join(f"{n}. {t.title} — {names.get(t.assignee_agent_id or 0, 'waiting for a hire')} ({t.status.value})"
                     + ("  ← you" if t.id == task.id else "") for n, t in enumerate(steps, 1))  # fmt: skip
    deps = await results_text(db, mission, only=list(task.depends_on or [])) if task.depends_on else ""
    return (f"\n\nThis task is one step of the mission \"{mission.title}\". The Board asked:\n{mission.brief}\n\nPlan:\n{plan}"
            + (f"\n\nResults from the steps you build on:\n{deps}" if deps else "")
            + "\n\nDo only your step, completely, and finish with task_update (status review) and your full result. Use "
              "team_message if you need something from a teammate. The Chief combines everyone's results for the Board.")  # fmt: skip


def synthesis_prompt(mission: Mission, results: str) -> str:
    return (
        f"Your team finished the mission \"{mission.title}\".\n\nThe Board asked:\n{mission.brief}\n\nYour team's results:\n\n{results}\n\n"
        "Now write the final answer for the Board: one complete, polished result that combines and builds on the steps above "
        "(not a list of who did what). Use headings, bullets and tables where they help. Keep every important fact, number "
        "and link from the results; don't invent anything new. If a step is blocked or missing, say briefly what is "
        "missing and what you suggest. Reply with the final answer itself: it is posted to the Board automatically "
        "(don't call report_to_board)."
    )


async def finish(db: AsyncSession, mission: Mission, final_text: str, error: str | None) -> None:
    mission.final_output = final_text.strip() or (f"I couldn't put the final answer together: {error}" if error else "")
    mission.status, mission.finished_at = "done", utcnow()


async def cancel(db: AsyncSession, mission: Mission) -> None:
    mission.status, mission.finished_at = "cancelled", utcnow()
    for t in (await db.execute(select(Task).where(Task.mission_id == mission.id, Task.status.in_((*ACTIVE, TaskStatus.backlog))))).scalars():
        t.status, t.result_summary = TaskStatus.blocked, "The Board cancelled the mission."


async def mission_out(db: AsyncSession, mission: Mission) -> dict[str, Any]:
    steps = list((await db.execute(select(Task).where(Task.mission_id == mission.id).order_by(Task.id))).scalars())
    agents = {a.id: a for a in (await db.execute(select(Agent))).scalars()}
    index = {t.id: n for n, t in enumerate(steps, 1)}
    lead = agents.get(mission.lead_agent_id or 0)
    out_steps = []
    for n, t in enumerate(steps, 1):
        a = agents.get(t.assignee_agent_id or 0)
        state = t.status.value
        if t.status == TaskStatus.backlog:
            state = "waiting_hire" if t.waiting_hire_id else "waiting"
        out_steps.append({"n": n, "task_id": t.id, "title": t.title.split("] ", 1)[-1], "state": state,
                          "agent": {"id": a.id, "name": a.name, "avatar": a.avatar} if a else None,
                          "depends_on": [index[d] for d in t.depends_on or [] if d in index], "waiting_hire_id": t.waiting_hire_id,
                          "result": (t.result_summary or "")[:600]})  # fmt: skip
    done = sum(1 for s in steps if s.status in FINISHED)
    return {"id": mission.id, "title": mission.title, "brief": mission.brief, "status": mission.status, "conversation_id": mission.conversation_id,
            "lead": {"id": lead.id, "name": lead.name, "avatar": lead.avatar} if lead else None, "final_output": mission.final_output,
            "progress": {"done": done, "total": len(steps)}, "steps": out_steps,
            "created_at": mission.created_at.isoformat() if mission.created_at else None,
            "finished_at": mission.finished_at.isoformat() if mission.finished_at else None}  # fmt: skip
