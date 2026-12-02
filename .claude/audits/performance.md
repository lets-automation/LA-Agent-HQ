# Performance audit: LA Agent HQ (pre-launch)

Auditor: performance. Date: 2026-12-01. Scope: backend (FastAPI async, arq worker, scheduler), frontend polling/bundles, LLM cost per turn.
Expected scale: 1 company, 4 users, up to 15 agents 24/7, thousands of messages/runs/usage rows per month.
Method: read-only code review; every finding cites file:line. Nothing was run. Items marked **Needs verification** are inferred, not measured.

_Status: complete. 3 HIGH, 10 MEDIUM, 8 LOW._

## Summary

The app is in good shape for its scale on raw query efficiency: most hot lists have limits, indexes exist on the
columns that are filtered, CPU-heavy embedding and whisper work is offloaded to threads, and SWR does not poll
hidden tabs. The real risks are concentrated in a handful of places:

1. **The worker can starve the scheduler.** arq `max_jobs = 4` covers both agent drains and the per-minute
   heartbeat cron; with 4 agents busy, ticks are delayed and the tick then uses the *current* minute, so due
   duties (e.g. the 21:00 Board brief) are silently skipped. Only 4 of 15 agents can run at once.
2. **Prompt caching only covers tools + system.** The growing message history (tool loop up to 25 steps, chat
   history up to 100 messages with re-inlined file text) is never cached, so each step re-bills the whole
   transcript at full input price.
3. **SSE endpoints pin a DB connection for their whole life** (the `get_db` yield dependency closes only after the
   streaming response ends), so every open Activity tab and every streaming chat holds a pooled connection
   (default pool 5 + 10 overflow per process).
4. **Month-wide aggregation in Python** (budget summary + analytics load every `LLMUsage` row of the month as ORM
   objects; polled every 30 s / 60 s), plus unbounded chat/work-log loads that are polled every 10-15 s.
5. **Blocking work on the event loop**: PDF/DOCX/XLSX text extraction on upload and on knowledge ingest, and
   DOCX/XLSX/PPTX generation on download, run synchronously inside async handlers.
6. **Scheduler and history growth**: watchers are fetched sequentially inside the per-minute tick (slow sites
   stretch or overlap ticks); `run.created_at` is unindexed while the hourly run cap, Needs-attention (polled 20 s)
   and health queries filter on it; restarts/timeouts leave runs stuck in `running` and chats locked in `streaming`
   (409 + 2 s polling forever).

Otherwise the per-minute tick is cheap, shell polling is light (~9 req/min per visible tab, hidden tabs don't poll),
and heavy UI libraries are route-split.

## Findings

### BLOCKER

None found. Nothing here stops a launch at 4 users / 15 agents, but the two HIGH items about the worker and
caching should be fixed before relying on scheduled duties and before the bill grows.

### HIGH

#### H1. arq `max_jobs = 4` lets agent drains starve the heartbeat cron; late ticks skip due duties
- Evidence: `backend/app/worker.py:50` (`max_jobs = 4`), `backend/app/worker.py:47` (drain job timeout =
  `max_run_minutes*60*6` = 60 min by default), `backend/app/worker.py:48` (`cron(heartbeat_tick, second=0)`).
  arq 0.28 enqueues cron jobs into the same queue (`arq/worker.py:758-766`, `run_cron` -> `pool.enqueue_job`) and
  only picks jobs while `self.job_counter < self.max_jobs` (`arq/worker.py:389`, `start_jobs` 436-447).
  The tick computes the minute from wall-clock time, not the scheduled time:
  `backend/app/runtime/scheduler.py:61` (`minute = (now or datetime.now(tz))...`).
  Production runs in worker mode (`docker-compose.yml:26`, `RUN_MODE: worker`).
- Why: one `drain_agent` job processes *all* queued runs of an agent sequentially and can occupy a slot for up to
  an hour. When 4 agents are busy (normal during a mission or the evening brief), the heartbeat cron job waits.
  When it finally runs, `is_due()` is evaluated for the current minute, so every duty/heartbeat/routine that was due
  in the skipped minutes never fires (e.g. Chief's 21:00 Board brief). Retries, watchers and follow-ups also stall.
  Separately, only 4 of up to 15 agents can execute at once; the rest queue.
- Fix: run the scheduler outside the job pool (e.g. a separate `asyncio` task started in `on_startup` that calls
  `scheduler.tick()` every minute under the existing Redis NX lock, or a second tiny worker process with only the
  cron), and/or raise `max_jobs` to >= number of agents + 1 (runs are I/O-bound; the CLI path is already limited by
  `CLI_MAX_CONCURRENT`). Make `tick()` catch up: pass the scheduled minute (or track `last_tick` in Redis and
  evaluate every missed minute since).

#### H2. Message history is never prompt-cached; every tool step re-bills the full transcript
- Evidence: the only cache breakpoint is on the stable system block, `backend/app/runtime/context.py:48`.
  The tool loop re-sends the growing `messages` list on every step: `backend/app/runtime/agent_loop.py:116`
  (`gateway.stream(... messages=messages ...)` inside `while True`), `:122` and `:167` (assistant turn and tool
  results appended). `backend/app/llm/gateway.py:223-230` (`_api_call` builds `kwargs` with no top-level
  `cache_control`). `grep cache_control backend/app` finds only `context.py:48`.
- Why: tools render before system, so the existing breakpoint caches tools + stable prompt only. Everything after it
  (volatile system block with roster/memory/skills, the task brief, every tool result, web-fetch pages) is billed
  at full input price on every step. With `MAX_TOOL_STEPS=25`, input cost grows roughly quadratically with steps.
  On Claude Opus 5.5 a cache read is 0.05x the input price ($0.20 vs $4.00 per MTok), so steps 2..N of a run could
  be ~90%+ cheaper on the repeated prefix. Same for chat turns (see M5).
- Fix: add top-level automatic caching (`cache_control={"type": "ephemeral"}` on the request) in
  `gateway._api_call`, keeping the explicit system breakpoint (the documented "robust combination for agent loops").
  Verify with `usage.cache_read_input_tokens` in `LLMUsage` (already recorded). Note the cross-turn caveat in M5.

#### H3. SSE endpoints hold a pooled DB connection (idle in transaction) for the life of the stream
- Evidence: `backend/app/db/session.py:52-55` (`get_db` is a yield dependency). FastAPI (0.143 installed, 0.165
  locked) closes request-scoped yield dependencies only after the response has been fully sent
  (`fastapi/routing.py:147-153`: `request_stack` exits after `await response(scope, receive, send)`).
  `backend/app/api/activity.py:22-46`: `current_user` (`backend/app/api/deps.py:19-30`) runs SELECTs on the request
  session and never commits, then the generator streams for hours. `backend/app/api/chats.py:171-193`: after
  `commit()`, `db.refresh(user_msg)` / `db.refresh(assistant)` re-open a transaction that stays open while the chat
  turn streams (up to `MAX_RUN_MINUTES`). Pool is the SQLAlchemy default (5 + 10 overflow):
  `backend/app/db/session.py:32` (`create_async_engine(..., pool_pre_ping=True)` with no pool sizing).
- Why: each open Activity tab and each streaming chat pins one connection. 4 users with an Activity tab or two plus
  concurrent chats plus 10-30 s polling from every tab can exhaust the 15-connection pool in the API process; the next
  requests then block for the 30 s pool timeout and fail. Long "idle in transaction" sessions also show up as noise
  in Postgres monitoring.
- Fix: in the SSE handlers, do the auth/DB work, then `await db.close()` (or `db.commit()`/`rollback()` and expunge)
  before returning the `StreamingResponse`; or declare the session dependency with `Depends(get_db, scope="function")`
  for streaming routes (FastAPI >= 0.121). Also size the pool explicitly (`pool_size`, `max_overflow`,
  `pool_timeout`) for the api and worker processes.

### MEDIUM

#### M1. Budget summary and analytics load every `LLMUsage` row of the month into Python
- Evidence: `backend/app/api/budget.py:45` and `backend/app/api/budget.py:110`
  (`select(LLMUsage).where(created_at in month)...scalars().all()`), aggregated in Python loops at 52-64 and 126-136;
  analytics also builds `IN (...)` lists of every conversation and task id seen that month (113-118).
  Polled: `frontend/src/app/(app)/budget/page.tsx:38` (30 s) and
  `frontend/src/components/budget/usage-analytics.tsx:17` (60 s).
- Why: at 15 agents x ~10 calls/run x tens of runs/day this is tens of thousands of rows by month end; each poll
  materialises them as ORM objects on the event loop (hundreds of ms to seconds of CPU, tens of MB), 3 times a minute
  per open Budget tab.
- Fix: `GROUP BY` in SQL (agent, model, task top-20, day via `date_trunc` in IST or `func.date(created_at AT TIME
  ZONE ...)`; analytics via joins to `conversation`/`task`), or select only the needed columns. Drop the poll to
  60-120 s (spend changes slowly) or refresh on focus only.

#### M2. Chat view polls the whole conversation every 10 s; `GET /api/conversations/{id}` is unbounded
- Evidence: `frontend/src/components/chat/chat-view.tsx:75-79` (`refreshInterval: ... : 10_000` while idle);
  `backend/app/api/chats.py:111` (all messages, no limit, full `steps`/`cards` JSON via `message_out`).
- Why: long chats, especially the per-admin "Updates from <agent>" chats that every run reports into, grow without
  bound; each open chat re-downloads all messages and step logs every 10 s.
- Fix: return the last N messages with a `before_id` cursor for scroll-back, and poll with `?after_id=` (or a
  cheap `updated_at`/last-message-id check) instead of refetching everything. Trim `steps` in the list payload.

#### M3. Agent "Work & progress" loads every chat message of the viewer with that agent (polled every 15 s)
- Evidence: `backend/app/services/work.py:106-110` (all `Message` rows of all the viewer's conversations with the
  agent, no limit, full rows) and only then keeps `pairs[-limit:]` (123); `backend/app/services/work.py:71` loads full
  `Run` rows (incl. `steps_json`) for up to 100 tasks just to count attempts and read the last error.
  Polled by `frontend/src/components/agents/agent-work.tsx:124` (15 s).
- Why: for the Chief (most chats, plus the Updates chat) this is the whole chat history every 15 s per open profile.
- Fix: query only the latest `limit` user messages (`ORDER BY id DESC LIMIT`) and their following assistant reply;
  load runs with `select(Run.task_id, Run.status, Run.error, Run.id)` or an aggregate; `load_only` for messages.

#### M4. Blocking file parsing and document generation inside async handlers
- Evidence: upload: `backend/app/api/files.py:35` (`files_svc.store`, sync write) and `:39`
  (`files_svc.extract_text`, pypdf/docx/openpyxl on up to 20 MB, `backend/app/services/files.py:70-78`).
  Knowledge ingest: `backend/app/rag/store.py:61-62` (`read_bytes()` + `extract_text` on the loop; only embedding is
  in `asyncio.to_thread`, line 67). Downloads: `backend/app/api/tasks.py:326`, `:332`, `:337`
  (`slides_to_pptx`, `markdown_to_docx`, `csv_to_xlsx_chart` synchronously). Chat history:
  `backend/app/services/files.py:115-117` (`image_block` reads + base64-encodes images synchronously on every turn,
  called from `backend/app/runtime/chat.py:65`).
- Why: a large PDF can take seconds to parse; during that time the API process cannot serve any request or SSE
  event (and in inline mode, no agent runs or scheduler tick either).
- Fix: wrap these in `await asyncio.to_thread(...)` (or `run_in_threadpool`), as already done for embeddings and
  whisper.

#### M5. Chat turns resend up to 100 messages and re-inline attached file text every turn, uncached
- Evidence: `backend/app/runtime/chat.py:34` (`HISTORY_LIMIT = 100`), `:39-72` (every turn re-inlines each
  attachment's extracted text, up to 200k chars per file, and re-encodes images); no token budget. The volatile
  system block carries the time to the minute (`backend/app/runtime/context.py:45`) and the live roster/memory,
  placed before the messages.
- Why: a chat with a large PDF re-sends ~50k tokens per turn; with no message-level cache and a per-minute timestamp
  ahead of the history, even H2's fix only helps *within* a turn, not across turns. Long chats can also approach the
  context window with no trimming.
- Fix: cap history by tokens/characters (keep the first user turn + recent turns, summarise or drop old tool-heavy
  ones); after H2, move the volatile tail (time, roster, memory) after the history (e.g. a mid-conversation
  `role: "system"` message at the end, supported on Opus 5.5 / Sonnet 5.5) or reduce the timestamp to the date so the
  history prefix can be read from cache across turns.

#### M6. `/api/runs` loads full `steps_json` and `summary` for every row of the list
- Evidence: `backend/app/api/tasks.py:360-367` (`select(Run)` up to 200 rows) and `run_row` (`len(r.steps_json)`,
  `r.summary[:400]`). Polled by `frontend/src/app/(app)/agents/[id]/page.tsx:77` (10 s) and
  `frontend/src/app/(app)/activity/page.tsx:52` (30 s).
- Why: each run's step log is up to 25 x ~2 KB plus a 4 KB summary; 50 rows every 10 s per open agent page is
  several MB/min of DB reads that are thrown away.
- Fix: select only list columns and compute step count in SQL (`json_array_length`) or store a `steps_count` column;
  use `defer(Run.steps_json)`.

#### M7. Per-call budget checks run 2-4 month-wide SUM queries and ~5 short sessions per model call
- Evidence: `backend/app/llm/gateway.py:126` and `:132` (`spent_this_month()` company + agent in `ensure_allowed`),
  `:252` (`alerts.check_budgets` repeats both SUMs, `backend/app/services/alerts.py:58-60`), `:315`
  (`plan_alerts(await engines.route(...))` after every call, which reads `.engine-limits.json` synchronously,
  `backend/app/services/engines.py:101-103`).
- Why: each SUM scans all of the month's usage rows (index on `created_at` only, `backend/app/models/usage.py:16`).
  Cheap today relative to model latency, but it scales with month volume and is repeated on every tool step of every
  agent.
- Fix: compute company + agent spend in one query per call (or cache spend in-process for a few seconds and add the
  just-recorded cost); add a composite index `(company_id, created_at)` (and `(agent_id, created_at)`) on `llm_usage`.

#### M8. Watchers are fetched one by one inside the scheduler tick, holding a DB session across network I/O
- Evidence: `backend/app/runtime/scheduler.py:125-126` (`watchers_svc.run_due()` awaited inside `_tick_company`);
  `backend/app/services/watchers.py:157-164` (one session open while up to 20 watchers are checked sequentially, commit
  only at the end); per watcher a robots.txt fetch (10 s timeout, `watchers.py:67`) plus the page (20 s,
  `watchers.py:35`, `:81`); `last_checked_at` is set in memory (`watchers.py:125`) but committed only after all checks.
  The whole body is read before truncation (`r.content[:MAX_BYTES]`, `watchers.py:90`); regex cleanup and two
  `difflib.unified_diff` passes over up to 60k chars run on the event loop (`watchers.py:41-57`, `:94-97`).
- Why: a few slow or hanging sites stretch one tick to minutes. Inline mode (`scheduler.run_forever`, sequential)
  then skips the minutes in between (same "current minute" problem as H1). Worker mode starts the next minute's tick
  concurrently; it sees the old `last_checked_at` and re-checks the same watchers (duplicate fetches, possibly
  duplicate tasks/alerts) while each tick also occupies one of the 4 arq slots. The open session sits idle in
  transaction during the HTTP calls.
- Fix: run watchers as their own background job (not inside the tick), check them concurrently with a small
  semaphore and an overall deadline, commit `last_checked_at` before fetching (claim), and stream the response with a
  byte cap. Move `page_text`/diff into `asyncio.to_thread`.

#### M9. `run.created_at` has no index; several hot queries scan run history, and `/api/attention` loads 3 days of runs
- Evidence: `backend/app/models/work.py:123-143` (indexes on `agent_id`, `status`, `task_id`, `retry_at`; none on
  `created_at`). Queries filtering on it: `backend/app/runtime/queue.py:49-50` (hourly cap count on every
  `enqueue_run`: `agent_id = ? AND trigger != 'chat' AND created_at >= now-1h`, i.e. all of that agent's runs ever),
  `backend/app/api/attention.py:34-36` (all succeeded runs of the last 3 days loaded as full ORM rows incl.
  `steps_json`/`summary`, then an O(succeeded x failed) Python loop), `backend/app/api/health.py:111-112`,
  `backend/app/tools/reports.py:45`. `/api/attention` is polled every 20 s
  (`frontend/src/components/activity/needs-attention.tsx:23`).
- Why: run volume grows every month (15 agents, up to `MAX_RUNS_PER_HOUR=30` each); the `status='succeeded'` index
  matches almost every row, so these become full scans that get slower forever, and attention transfers MBs of step
  logs every 20 s just to compute "was this failure made up for".
- Fix: add `Index("ix_run_agent_created", "agent_id", "created_at")` and `Index("ix_run_created_at", "created_at")`
  (migration); in attention select only `(agent_id, task_id, max(id))` grouped, filtered to the failed runs' agent/task
  pairs.

#### M10. Orphaned state after a restart or job timeout: stuck "running" runs and chats locked in "streaming"
- Evidence: drain jobs are cancelled by arq after 60 min (`backend/app/worker.py:47`), and `drain()` only catches
  `Exception` (`backend/app/runtime/queue.py:90-96`), so a cancelled `execute_run` leaves its Run in `running`.
  Nothing on startup or in the tick resets `running` runs or `streaming` messages (`backend/app/main.py:65-99`,
  `backend/app/runtime/scheduler.py`). A chat turn runs as an in-process task in the API
  (`backend/app/runtime/chat.py:197-221`); if the API restarts (e.g. `scripts/update.sh`) mid-turn, the assistant
  message stays `streaming`: `_busy()` then rejects every new message with 409 (`backend/app/api/chats.py:166-178`)
  and the open chat polls every 2 s forever (`frontend/src/components/chat/chat-view.tsx:74-77`).
- Why: a busy agent with more than ~6 long runs queued exceeds the 60-min drain timeout; deploys interrupt chats. The
  result is permanent "working" badges (`backend/app/api/agents.py:72`), a locked chat, and endless 2 s polling.
- Fix: on API/worker startup (and from the tick for anything older than `MAX_RUN_MINUTES` + margin) mark `running`
  runs failed (with retry) and `streaming` messages `error`; catch `asyncio.CancelledError` in `drain` to mark the
  current run before re-raising; let a drain job exit after N runs and re-dispatch instead of draining for an hour.

### LOW

#### L1. Leads list returns up to 1,000 rows plus two DISTINCT facet scans every 30 s
- Evidence: `backend/app/api/leads.py:72-82` (`limit(1000)`, `select(Lead.industry).distinct()`,
  `select(Lead.city).distinct()`), `func.lower(...)` filters at 60-63 (not index-friendly); polled by
  `frontend/src/app/(app)/leads/page.tsx:76` (30 s).
- Fix: paginate (e.g. 100 per page), cache facets or compute them only on first load, poll less often.

#### L2. Task list returns full descriptions (up to 20k chars) for 500 tasks every 10 s
- Evidence: `backend/app/api/tasks.py:119-138` (`limit(500)`, `task_row` includes `description`, `result_summary`);
  polled by `frontend/src/app/(app)/tasks/page.tsx:201` (10 s).
- Fix: send a short preview in the list; the detail endpoint already has the full text. Poll at 20-30 s.

#### L3. In-process rate-limit counters are never evicted
- Evidence: `backend/app/services/ratelimit.py:22` (`_local` defaultdict keyed per IP/user), entries replaced but never
  deleted (41-44). Used for every `/api` request in inline mode or while Redis is down (`backend/app/main.py:112`).
- Why: grows by one entry per distinct key; negligible for 4 internal users, but unbounded in principle.
- Fix: drop entries whose window is older than the current one when the dict passes a size threshold.

#### L4. `_review_locks` per mission lead never removed
- Evidence: `backend/app/services/missions.py:30`, `:201` (`setdefault(lead_id or 0, asyncio.Lock())`).
- Why: keyed by lead agent id, so bounded by the number of agents (<= 15). No action needed beyond awareness.

#### L5. Streaming chat re-parses Markdown and auto-detects code languages on every text delta
- Evidence: `frontend/src/components/chat/markdown.tsx:36-41` (`rehypeHighlight` with `detect: true`; memoised by
  content, but the streaming message's content changes on each delta); every SSE `text` event calls `setMessages`
  (`frontend/src/components/chat/chat-view.tsx:126`, `applyEvent` case `"text"` at :38).
- Why: long answers with code blocks get re-parsed and re-highlighted (trying every bundled grammar) dozens of times
  per second; noticeable CPU on laptops/phones. highlight.js common grammars ship with every page that renders
  Markdown (chat, task, deliverable, run list).
- Fix: batch deltas per animation frame (`requestAnimationFrame`) before `setMessages`; set `detect: false` (only
  highlight fenced blocks with a language) or skip highlighting while `status === "streaming"`.

#### L6. API JSON is sent uncompressed in production
- Evidence: `Caddyfile` applies `encode zstd gzip` only to the Next.js handle; `@api` goes to FastAPI without it;
  no `GZipMiddleware` in `backend/app/main.py:104-121`.
- Why: the larger polled payloads (conversation detail, tasks, runs, leads up to 1,000 rows) travel at full size.
- Fix: add Starlette `GZipMiddleware` (it skips `text/event-stream`) or an `encode` matcher on `@api` that excludes
  event streams (keep `flush_interval -1` for SSE).

#### L7. Subscription (CLI) engine throughput is 2 concurrent model calls per process, one subprocess per call
- Evidence: `CLI_MAX_CONCURRENT=2` (`.env.example:38`, `backend/app/config.py:138`), semaphore
  `backend/app/llm/cli_backend.py:306-310`, used at `:523` and `:538`; each call spawns the CLI in a temp dir.
- Why: by design (plan rate limits), but combined with H1 it means at most 2 agents make progress at a time in the
  worker; every tool step pays process start-up. Whether the CLI caches the re-sent transcript is **Needs
  verification**.
- Fix: document the trade-off in Settings; consider 3-4 for the Claude plan after measuring rate-limit events.

#### L8. Chat search uses `ILIKE '%q%'` over all message text
- Evidence: `backend/app/api/chats.py:84-88` (`exists(... Message.content.ilike(like))`).
- Why: sequential scan of every message of the user's chats per (debounced) keystroke; fine at thousands of
  messages, slow at hundreds of thousands. `history_search` (`backend/app/tools/learning.py:98-114`) is similar.
- Fix: a `pg_trgm` GIN index on `message.content` (Postgres only) when volume grows.

## Checked and fine
- **Scheduler tick cost (apart from H1/M8):** per company per minute it loads active agents and distinct queued-run
  agent ids (`scheduler.py:83-85`), evaluates crons in memory, runs `has_work` (2 indexed `LIMIT 1` queries) only for
  agents whose heartbeat is due, one follow-up query (`outreach.py:163-164`, limit 20), all enabled routines,
  retries (limit 20, indexed `retry_at`), and reads `.engine-limits.json`. Paused companies are skipped. This is small
  at 15 agents.
- CPU-heavy embedding (`rag/store.py:67`, `:101`) and whisper (`services/voice.py`, `asyncio.to_thread` + lock) are
  off the event loop; the e5 model download happens inside the thread.
- Event fan-out caps each subscriber queue at 1,000 events (`runtime/events.py:27-30`); subscribers are removed on
  disconnect. Background task sets discard finished tasks (`queue.py:105-107`, `telegram.py:425-426`,
  `channels.py:273-274`). Gateway client cache is per API key (bounded).
- SWR does not poll hidden tabs (default `refreshWhenHidden: false`; global config
  `frontend/src/components/providers.tsx:12`). Shell-level polling is ~9 requests/min per visible tab (alerts 30 s,
  company 30 s, plan guard 60 s, approvals summary 15 s).
- `@xyflow/react` (org page) and `@dnd-kit/core` (tasks page) are imported only by their routes, so the App Router
  splits them out of other pages.
- Most list endpoints are bounded: tasks 500, deliverables 200, runs <= 200, inbox 50, alerts 50, lead messages 500,
  conversations 200, agent work log <= 300 (but see M3).
- Indexes exist for the main filters (`llm_usage.created_at`, `task.status`, `inbox_item.read`, `run.status`,
  `lead.next_followup_at`, every `company_id`).

## Notes (not performance defects)
- `config/pricing.yaml` prices `claude-sonnet-5-5` cache reads at $0.20/MTok; current Anthropic docs list $0.10.
  This over-reports cost (safe direction). **Needs verification** against the live pricing page.
