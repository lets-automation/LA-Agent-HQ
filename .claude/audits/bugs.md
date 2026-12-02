# Bugs audit (LA Agent HQ, pre-launch)

**Summary:** 0 BLOCKER, 6 HIGH, 7 MEDIUM, 7 LOW. Every item was checked by re-reading the code. H4 was reproduced with a snippet; H6 was checked against the installed arq source. Not run: the full test suite or the app.

Areas covered: runtime (queue, runner, agent_loop, chat, scheduler, worker), gateway + CLI backend, tenancy/session, approvals (API + Telegram), hiring, missions, deep research, budget/alerts, tasks/deliverables API, uploads, watchers, follow-ups, frontend chat view + promise handling.
Not covered in depth (time): leads import/export, quality/eval service, MCP, Slack/Discord channels, templates/companies delete.

**Fix first:** H1 + H2 (restart recovery: one startup sweep fixes both), H3 (double-executed external actions), H6 (missed duties), H5 (photos breaking chats), H4 (Gujarati downloads).

---

## HIGH

### H1. A restart during a chat turn locks that chat for good (409 on every send and regenerate)
- **Where:** `backend/app/api/chats.py:166-178` (`_busy` = any message with `status == "streaming"`), `chats.py:201-202` (regenerate does the same check), `backend/app/runtime/chat.py:186/211` (placeholder created as `streaming`, only set to complete/error by the in-process task). Frontend: `frontend/src/components/chat/chat-view.tsx:74,77,192` (`serverBusy` disables the composer and polls every 2 s forever).
- **Failure:** an API restart (deploy via `scripts/update.sh`, a crash, a container restart) while the Chief is answering kills the asyncio task. The assistant message stays `streaming` forever. After that: send → 409 "Still answering the previous message", regenerate → 409, the UI composer stays disabled and polls every 2 s. Nothing ever clears it (grep: no startup cleanup of `streaming` messages anywhere). The Telegram chat behaves the same way (`services/telegram.py:295-298`, until the user sends `/new`). Slack/Discord do too (`services/channels.py:71`).
- **Fix:** at API startup (lifespan, inline and worker mode), set `Message.status='streaming'` → `error` ("Interrupted by a restart, please regenerate"). Also treat a streaming message older than about MAX_RUN_MINUTES+5 min as not busy in `_busy`.

### H2. Runs left `running` forever after a worker/API restart or an arq timeout
- **Where:** `backend/app/runtime/runner.py:156` (status → running) and `runner.py:182-187` (the only place it becomes final); `backend/app/runtime/queue.py:89-97` catches only `Exception`, but cancellation (`CancelledError`, arq job timeout, process shutdown) is a `BaseException`; `backend/app/worker.py:47` (drain job timeout = `max_run_minutes*60*6`, so a drain that works through several long runs is cancelled mid-run); `runtime/chat.py:116` (chat runs created as running, and the crash handler at `chat.py:207-214` never closes the Run).
- **Failure:** the agent shows as "working" forever (`api/agents.py:72`), Settings → System health counts stuck "running" runs (`api/health.py:111`), and the run timeline polls every 2 s (`run-list.tsx:47`, `run-timeline.tsx:21`). For a **mission** run (trigger `mission`) the mission stays `synthesizing` and is never finished, so the mission card polls every 3 s forever (`mission-card.tsx:33`). The scheduler only re-dispatches `queued` runs (`scheduler.py:85,128`), never `running` ones.
- **Fix:** at worker start (and at API start in inline mode), mark `running` runs older than MAX_RUN_MINUTES as failed with `retry_at` set (they then flow into the existing self-healing retry). Wrap `execute_run` in `try/finally` so a cancelled run is marked failed. In `chat.start_turn`'s except branch, close the Run too.

### H3. An approval can be executed twice (double WhatsApp/email/Claude Code fire)
- **Where:** `backend/app/services/approvals.py:41-63`: the `status != pending` check is done in memory, with no row lock and no conditional UPDATE, and the external `handler` runs **before** the commit. Callers: `api/approvals.py:66-75`, Telegram `services/telegram.py:238-261`, Slack/Discord/WhatsApp `approve 12` (`services/channels.py`).
- **Failure:** the founder taps ✅ in Telegram while the web Approvals page (or the chat card in another tab, or a second admin) clicks Approve. Both requests read `pending`, both run the handler, and the client gets the WhatsApp message or email twice, or the Claude Code routine fires twice. The handler takes seconds (SMTP/HTTP), so the window is wide. Telegram updates are handled one after another, so a double tap inside Telegram alone is safe; the problem is between channels.
- **Fix:** claim the approval first: `UPDATE approval SET status='executing' WHERE id=:id AND status='pending'` and commit. Run the handler only if rowcount == 1, then set executed/failed. (Or use `SELECT … FOR UPDATE` on Postgres plus a status re-check.)

### H4. Downloading a deliverable with a Gujarati/Hindi title gives a 500 error
- **Where:** `backend/app/api/tasks.py:303` (`safe = "".join(ch if ch.isalnum() …)` keeps Unicode letters) → `tasks.py:341` puts it in the `Content-Disposition` header. Same pattern at `api/companies.py:111-113` (company template export with a non-Latin company name).
- **Failure:** Starlette encodes header values as latin-1. A title like "Research: સુરત textile" (deep research titles come straight from the question, `services/research.py:146`) raises `UnicodeEncodeError` → 500, and Word/PPTX/XLSX download is impossible for that deliverable. **Reproduced:** `Response(b'x', headers={'Content-Disposition': 'attachment; filename="Research_ સ_રત textile.docx"'})` → `UnicodeEncodeError: 'latin-1' codec can't encode character 'સ'`.
- **Fix:** keep only ASCII in `filename=` (`ch.isascii() and ch.isalnum()`), and add RFC 5987 `filename*=UTF-8''<percent-encoded original>` so browsers still show the real name.

### H5. A phone photo over 5 MB permanently breaks the chat it was sent in
- **Where:** `backend/app/api/files.py:27-46` accepts images up to `MAX_UPLOAD_MB=20` (`config.py:107`). `backend/app/services/files.py:115-118` (`image_block`) sends the raw bytes base64-encoded with no resize or size check (grep: no PIL/resize anywhere). `runtime/chat.py:60-65` re-sends every image in the last 100 messages on every turn.
- **Failure:** the Messages API rejects images over 5 MB (and over 8000 px on a side). A normal 6-8 MB phone photo turns that turn into "Claude rejected the request: …", and because the image is part of the history, every later turn and every regenerate in that chat fails the same way. The CLI engines get the same payload (`cli_backend._claude` stream-json image blocks).
- **Fix:** at upload, downscale images with Pillow to ≤ 1568 px long edge / ≤ 4.5 MB (JPEG/WebP), or reject images over 5 MB with a clear message. Also apply M3's history trimming so one bad attachment can't poison the chat.

### H6. Scheduled duties are skipped while the worker is busy (21:00 Board brief can silently not run)
- **Where:** `backend/app/worker.py:27-32,47-50`: `heartbeat_tick` is an arq cron job in the same queue as `drain_agent`, with `max_jobs = 4`. Drain jobs can last up to `max_run_minutes*6` = 60 min. `scheduler.tick()` is called with no `now`, so it evaluates `datetime.now()` at **execution** time (`scheduler.py:61`), and the Redis minute lock also uses execution time (`worker.py:30`). Checked against arq: `run_cron` enqueues into the normal queue, and jobs start only while `job_counter < max_jobs` (`arq/worker.py:389,443`).
- **Failure:** when 4 agents are running (one mission with 4 parallel steps is enough), cron ticks wait in the queue. When they finally run, each one evaluates "now", not the minute it was scheduled for, and ticks that land in the same minute are dropped by the NX lock. `croniter.match` only fires on the exact minute, so duties due in that window (the Chief's 21:00 brief, the 07:00/09:30 duties, routines) never run that day, with no log or alert.
- **Fix:** pass the scheduled minute: `scheduler.tick(now=datetime.fromtimestamp(ctx["score"]/1000, tz))` (arq puts the scheduled time in `ctx["score"]`) and lock on that minute. Also reserve capacity for ticks (raise `max_jobs`, or run the cron in its own worker/queue). Optionally catch up missed minutes since the last tick stamp.

---

## MEDIUM

### M7. Uploads parse PDFs/Excel on the event loop, so the whole API freezes
- **Where:** `backend/app/api/files.py:39` calls `files_svc.extract_text` synchronously (pypdf/openpyxl/python-docx, `services/files.py:70-112`). Same at `backend/app/rag/store.py:62` (knowledge ingest; only the embedding step is in `to_thread`). For `.xlsx`, every row is turned into text **before** the 200k truncation (`files.py:89-97,110`).
- **Failure:** uploading a 20 MB PDF or a big Excel sheet blocks the single event loop for seconds to minutes. Meanwhile all SSE chat streams stall, other users' requests hang, Telegram polling stops, and in inline mode the scheduler stalls too.
- **Fix:** `text = await asyncio.to_thread(files_svc.extract_text, filename, data)` in both places, and stop collecting rows once `MAX_TEXT_CHARS` is reached.

### M1. Deep research job stuck "researching/writing" forever on any non-LLM error
- **Where:** `backend/app/services/research.py:110-142` catches only `LLMError`. `research.py:128` uses `asyncio.gather` with no `return_exceptions`. Spawned with `queue.spawn` (`tools/missions.py:151`), which has no error logging (`runtime/queue.py:100-104`).
- **Failure:** any other exception leaves the job non-terminal, and the research card polls `/api/research/{id}` every 3 s forever (`research-card.tsx:23`). Examples: a researcher's web lookup on the subscription engine timing out (`cli_backend._run` raises a bare `TimeoutError`, not caught by `executor._web_tool`, which only catches `CLIError`, see M4), a DB error in `_save`, or `job` being None at `research.py:150` (job deleted). A restart mid-job does the same.
- **Fix:** wrap the whole pipeline in `try/except Exception` → `_save(status="failed", error=…)`. At startup, fail non-terminal jobs older than 1 h.

### M2. Mission can stall in `running` when two steps finish at the same moment
- **Where:** `backend/app/services/missions.py:113-146` (`advance` decides from statuses read in its own transaction); called from `tasks.set_status` → `on_step_status` (`missions.py:149-158`) inside each agent's run transaction (`runner.py:202-218`) and in `review_step` (`missions.py:202-221`). The `_review_locks` lock (`missions.py:30,201`) is per lead **and per process**, and it doesn't cover runner/tool paths (a step going `blocked`, or `review_gate=False` missions).
- **Failure:** steps A and B finish concurrently (two agents' runs commit at about the same time; with the gate on: one review accepts A while B's run sets `blocked`). Each transaction still sees the other step as active, so neither starts dependent step C and neither moves the mission to `synthesizing`. Nothing calls `advance` again later (only callers: `missions.py:102,158,234`), so the mission never finishes and its card polls every 3 s.
- **Fix:** have the scheduler tick call `advance` for every `running` mission whose steps have all stopped changing (cheap, no LLM), or serialise `advance` per mission with `SELECT … FOR UPDATE` on the mission row.

### M3. Chats with several large attachments break permanently ("prompt is too long")
- **Where:** `backend/app/runtime/chat.py:34,39-72`: each turn re-sends the last 100 messages with every attached file's extracted text inlined (`f.text`, up to 200k chars per file, see CLAUDE.md uploads) and images re-encoded each time.
- **Failure:** after 3-4 big PDFs/XLSX in one chat (Gujarati text costs many tokens per character), every later turn exceeds the context window. The API returns 400 → "Claude rejected the request: prompt is too long", and the chat can't be used again (regenerate also fails). It is costly before it fails, too.
- **Fix:** add a token/char budget in `_history`: inline full file text only for the latest user message, and replace older attachments with a short stub such as `<file name=… (shown earlier)>`, or trim the oldest turns until under budget.

### M4. Subscription-engine web lookups that time out crash the whole run
- **Where:** `backend/app/llm/cli_backend.py:352-357` re-raises `TimeoutError`/`CancelledError` (not `CLIError`); `backend/app/runtime/executor.py:32-35` (`_web_tool`) catches only `CLIError`, and it returns before the generic `except Exception` at `executor.py:90`.
- **Failure:** a slow WebFetch through `claude -p` that passes `max_run_minutes` raises out of `execute_tool` → `run_loop` → the run crashes ("Internal error while running.", no retry note on the task). In chat, the turn shows "Something went wrong" and the Run row stays `running` (H2). In deep research, the job hangs (M1).
- **Fix:** in `_web_tool`, catch `Exception` (log it) and return `f"{name} failed: timed out"` as a tool error.

### M5. Budget-exhausted runs: inbox items re-opened plus a new "needs attention" alert (and Telegram ping) every heartbeat
- **Where:** `backend/app/runtime/runner.py:189-201` (non-retryable failure → `needs_attention`, consumed inbox items set back to unread), `runner.py:223-227` (alert key `run_failed:{run_id}` is unique per run, so dedupe never applies); `scheduler.py:112-116` (`has_work` sees the re-opened unread items).
- **Failure:** when the company budget is used up, every due heartbeat/duty of every agent with inbox items makes a failed Run plus a new Board alert, and each alert is broadcast to Telegram (`telegram.py:177-179`), until the budget is raised. The scheduler doesn't hold for budget the way it does for plan limits (`scheduler.py:96-98`).
- **Fix:** don't fire per-run alerts for `BudgetExceeded`/paused (the budget alert already exists). Key the alert per agent+day, or skip heartbeats in `_tick_company` while `spent >= limit`.

### M6. Spawned background jobs fail silently
- **Where:** `backend/app/runtime/queue.py:100-104`: `spawn` adds no done-callback that logs exceptions. Used for review_step, after_task_done, ingest_doc, quality runs, research (`grep spawn(`). Also Telegram chat tasks (`telegram.py:424-426`, `_chief_chat` has no try/except).
- **Failure:** an exception in a mission review leaves the step in `review` forever (the mission stalls with no log line until GC prints "Task exception was never retrieved"). A crash in `_chief_chat` (e.g. TelegramError on `send`) means the founder never gets an answer and nothing is logged.
- **Fix:** add a done-callback in `spawn` that logs `task.exception()` (and for `review_step`, accept the step on error like the LLMError path does).

---

## LOW

### L1. Company budget of 0 blocks all calls, including $0 subscription calls
- `backend/app/llm/gateway.py:125-130`: `spent >= limit` with limit 0 → refused, even on `claude-cli`/`codex-cli` where cost is always 0. Agents treat 0 as "no limit" (`gateway.py:131`), so this is inconsistent. A founder on a subscription who sets the API budget to 0 stops every agent. Fix: treat `<= 0` as unlimited (or validate `> 0` in the company API), and skip the company budget check for CLI engines.

### L2. arq drain re-dispatch gap (worker mode)
- `backend/app/runtime/queue.py:64-67` + `worker.py:47`: `enqueue_job(_job_id="drain:<id>")` returns None while that agent's drain job still exists (between its last "no run" check and the job finishing). The new run then waits for the next scheduler tick (up to 60 s; `scheduler.py:128`). Mostly latency. Fix: after `drain` returns, re-check for queued runs once more, or use a short Redis flag like inline mode's `_again`.

### L3. Self-healing retry silently dropped when the hourly cap or dedupe hits
- `backend/app/runtime/scheduler.py:137-146`: `retry_at` is cleared and committed **before** `enqueue_run`. If `enqueue_run` returns None (MAX_RUNS_PER_HOUR, or an identical queued run), the retry is gone and no final "needs attention" alert fires. Fix: clear `retry_at` only when a run was queued.

### L4. Double hire approval → 500 instead of 400
- `backend/app/services/hiring.py:42-47`: in-memory pending check; a second concurrent approve creates a duplicate agent → unique-name IntegrityError → unhandled 500 (`api/hires.py:68-73` catches only AgentRuleError/ValueError). No data harm. Fix: conditional update or catch IntegrityError → 409.

### L5. `max_tokens` with no tool call is reported as success
- `backend/app/runtime/agent_loop.py:146-151`: `if not tool_uses: break` runs before the `max_tokens` check, so a text answer cut off at `LLM_MAX_TOKENS` is saved as a complete reply/result with no error. Fix: check `stop_reason == "max_tokens"` first and append a "(answer was cut off)" note.

### L6. Frontend fire-and-forget calls without `.catch` (unhandled rejections)
- `frontend/src/components/shell/alerts-bell.tsx:102` (`void api("/api/alerts/read"…).then(…)`, no catch). Clipboard copies: `components/chat/markdown.tsx:19`, `components/chat/message.tsx:90`, `app/(app)/routines/page.tsx:173`, `components/settings/ai-engines.tsx:192`, `components/settings/chat-channels.tsx:80`. On plain-HTTP LAN access (e.g. `http://192.168.x.x:3000`, which is not a secure context) `navigator.clipboard` is undefined. The copy buttons then throw a TypeError, silently do nothing, and log console errors (the e2e suite fails on any console error). Fix: add `.catch(() => toast.error("Couldn't copy"))` and a guard for `navigator.clipboard`. Other mutating calls checked (feedback, mission cancel, engine switch, kill switch, approvals) do handle errors.

### L7. Watchers download the whole page before the 2 MB cap
- `backend/app/services/watchers.py:83-92`: `r.content[:MAX_BYTES]` slices after the full body is in memory, and up to 20 watchers run one after another inside the scheduler tick (`watchers.py:159-162`), each up to 10 s (robots) + 20 s (page). This adds to H6 (a long tick) and to memory use on huge pages. Fix: stream with `client.stream()` and stop at MAX_BYTES; run watchers outside the tick, or with `asyncio.gather` and a small limit.

---

## Checked, no bug found
- Budget month bounds are IST and converted to UTC correctly (`gateway.py:99-112`, `api/budget.py:24-34`, including month length via `+32 days → day 1`). `AwareDateTime` normalises SQLite naive values.
- Tenancy ContextVar is copied into `asyncio.create_task`, so drains, spawns and chat turns keep the right company. Runner/chat/review set the company from the row.
- Chat history only re-sends text (no orphan `tool_use` blocks). An empty failed assistant turn leaves two user turns in a row, which the API merges.
- Telegram updates are handled one at a time (a double tap is safe) and long answers are chunked (`telegram.py:122-127`).
- Chat page is keyed by conversation id (`app/(app)/c/[id]/page.tsx`), so switching chats remounts it. Inline drains use the `_again` flag correctly.
- Rate limiter sees real client IPs (`uvicorn --proxy-headers`, Next rewrites send X-Forwarded-For).
