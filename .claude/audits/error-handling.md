# Error-handling audit: LA Agent HQ (pre-launch)

Auditor: error-handling. Scope: timeouts, retries, plain-language failures, leaked exception text, Next error pages,
frontend error states, background loops, secret-free logging. Read-only. Every item below was re-read in code.
Status: complete (2026-12-01). Totals: 0 BLOCKER, 4 HIGH, 9 MEDIUM, 8 LOW.

## Summary

Basics are mostly sound: every httpx call sets a timeout, the LLM gateway maps SDK errors to plain language,
external actions are never retried (correct: they are not idempotent), background loops (scheduler, Telegram,
Slack/Discord, Redis relay) catch and retry, and `lib/api.ts` turns network/5xx errors into plain text.

The real gaps are **recovery after a restart or crash** and **secrets in logs**:
1. Nothing resets `streaming` chat messages or `running` runs on startup. After any deploy/restart mid-answer the chat
   is locked for good (409 + disabled composer) and the run stays "working" forever.
2. httpx logs every request URL at INFO and the app logs at INFO, so the **Telegram bot token** (it sits in the URL
   path) lands in the container logs on every long poll.
3. The Next app has no `error.tsx` / `global-error.tsx` / `not-found.tsx`: one render bug blanks the whole app.
4. WhatsApp webhooks wait for a full Board chat turn (up to 10 min) before answering and return 500 if the reply
   fails, so WhatsApp redelivers and the Board gets duplicate, paid-for answers.
5. Several failure paths are not caught where they should be, so runs crash instead of failing cleanly
   (web lookup timeout on the subscription engines, research jobs, `drain` crash path skips retries and inbox restore).

## Findings

### BLOCKER

_None._

### HIGH

**H1. Orphaned `streaming` messages and `running` runs are never recovered: chats lock forever after a restart**
- Evidence: `backend/app/api/chats.py:166-178` (`_busy` → 409 "Still answering the previous message") and
  `chats.py:201-202`; `backend/app/runtime/chat.py:116` (Run created `running`) and `chat.py:204-216` (crash handler
  fixes only the message, never the Run); `frontend/src/components/chat/chat-view.tsx:74-77,192` (`serverBusy` keeps
  the composer disabled and polls every 2 s); same busy check in `services/telegram.py:295-298` and
  `services/channels.py:71-72`. No startup cleanup exists: `main.py:65-98` lifespan only seeds; grep for
  `"streaming"` / `RunStatus.running` finds no reset. `runtime/scheduler.py:279-280` re-dispatches only `queued`
  runs; `api/attention.py:41` only reports stuck `queued` runs; `api/agents.py:72` shows any agent with a `running`
  row as working.
- Why it matters: every `scripts/update.sh` deploy, OOM kill or worker restart during an answer or run leaves the
  conversation unusable (web, Telegram, Slack, Discord, WhatsApp all answer "still answering"), the agent shows
  "working" forever, its task stays `in_progress`, consumed inbox items are lost, and the Activity "Needs attention"
  panel shows nothing.
- Fix: in the API lifespan (and the worker `startup`), mark `Message.status == "streaming"` as `error` ("Interrupted
  by a server restart. Press Regenerate.") and `Run.status == running` older than `MAX_RUN_MINUTES` as `failed`
  with a `retry_at` (non-chat runs) and their inbox items put back to unread. Also let `_busy` ignore streaming
  messages older than `MAX_RUN_MINUTES + 2`. Add "stuck running" to `/api/attention`.

**H2. Telegram bot token is written to the logs on every request**
- Evidence: `backend/app/main.py:52` and `backend/app/worker.py:36` call `logging.basicConfig(level=logging.INFO)`;
  nothing lowers the `httpx` logger (grep for `getLogger("httpx")` / `setLevel` finds nothing). httpx logs
  `HTTP Request: <method> <full url> "<status>"` at INFO (checked in the installed httpx `_client.py`).
  The token is in the URL path: `services/telegram.py:71` (`f"{API}/bot{token}/{method}"`, called every ~50 s by
  `run_forever` at :436) and `telegram.py:335` (file download). Same mechanism logs webhook URLs whose path is
  often the secret (Zapier/Make style): `tools/external.py:76` (`LINKEDIN_WEBHOOK_URL`), `tools/outreach.py:106,125`
  (`WHATSAPP_WEBHOOK_URL`), and short-lived Discord interaction tokens at `services/channels.py:326`.
- Why it matters: breaks hard rule 2 ("Never log secrets"). Anyone with log access (docker logs, a log shipper,
  log backups) gets the bot token: they can send messages as the bot to the Board, and call `getUpdates`
  themselves to read (and swallow) the Board's messages and ✅/❌ presses before the app sees them.
- Fix: in `main.py` and `worker.py` after `basicConfig`: `logging.getLogger("httpx").setLevel(logging.WARNING)` and
  the same for `httpcore`. Rotate the Telegram token if real logs already exist.

**H3. No error boundary or not-found page in the Next app**
- Evidence: `frontend/src/app` holds only `layout.tsx`, `(app)/layout.tsx`, pages and `login/`; no `error.tsx`,
  `global-error.tsx` or `not-found.tsx` anywhere (`find frontend/src/app -name "error*" -o -name "not-found*"`
  returns nothing). Every page is a client component reading API data directly (e.g.
  `components/agents/agent-work.tsx:124-130`).
- Why it matters: any render-time exception (an unexpected `null` from the API, a card with a missing field) shows
  Next's bare "Application error: a client-side exception has occurred" white screen with no way back except a
  manual reload; unknown URLs get the unbranded default 404 outside the app shell.
- Fix: add `src/app/(app)/error.tsx` (client component: plain message + "Try again" calling `reset()` + link home),
  `src/app/global-error.tsx` (own `<html><body>`), and `src/app/not-found.tsx` with a link back to `/`. Check
  `frontend/node_modules/next/dist/docs/` for the Next 16 signatures first (CLAUDE.md).

**H4. WhatsApp webhooks run a whole Board chat turn inside the HTTP request; reply failures return 500**
- Evidence: `backend/app/api/integrations.py:29-39` `_board_message` → `services/channels.py:394-403`
  `handle_whatsapp_from_board` → `handle_text` → `chat_turn`, which waits for the full agent turn
  (`channels.py:79-81`, up to `MAX_RUN_MINUTES` = 10 min) before the webhook answers. Called un-guarded from the
  generic endpoint (`integrations.py:73`) and from the Meta endpoint inside a `try` that catches only `ValueError`
  (`integrations.py:130-137`). The reply goes out via `send_raw` (`tools/outreach.py:95-111`), which raises
  `ToolError`, a plain `Exception` subclass (`tools/base.py:48`), so a failed reply turns into an HTTP 500.
- Why it matters: Meta (and most WhatsApp gateways) expect a quick 200 and redeliver on a timeout or a 5xx
  (Meta's exact timeout/retry schedule: Needs verification). Each redelivery of a Board message starts another
  chat turn (Board messages have no `external_id` dedupe; that exists only for lead messages in
  `outreach.record_inbound`), so the Board gets duplicate answers and pays for duplicate model calls; the
  comment at `integrations.py:138` ("always 200 once verified, so Meta doesn't retry forever") does not hold.
- Fix: answer the webhook at once and run the Board turn in the background (`queue.spawn(...)`), dedupe Board
  messages on the WhatsApp message id, and catch `Exception` around the Board path (log it, still return 200).

### MEDIUM

**M1. Run crashes skip self-healing: no retry, inbox items lost, task left `in_progress`, no event/alert**
- Evidence: `backend/app/runtime/queue.py:89-97` catches a crashed `execute_run` and only sets
  `failed` + "Internal error while running."; the retry/inbox-restore/task-comment/alert logic lives after
  `run_loop` in `runtime/runner.py:403-448` and never runs on a crash. Inbox items were already marked read at
  `runner.py:360-364`. `run_loop` lets non-`LLMError` exceptions out (`runtime/agent_loop.py:115-120` catches only
  `LLMError`), e.g. a DB error in `gateway.record_usage` (`llm/gateway.py:166-168`) or the H-level paths in M2/M3.
- Why it matters: a transient crash silently drops the agent's work instead of retrying in 2/10 min as designed.
- Fix: wrap `run_loop` in `execute_run` with `except Exception` → build a `LoopResult(error="Internal error…",
  stop="error", retryable=True)` and fall through to the normal finish block; keep the `drain` catch as last resort.

**M2. Subscription web lookups: timeout not caught, and one lookup can eat the whole run**
- Evidence: `runtime/executor.py:207-209` catches only `CLIError` around `cli_backend.web_lookup`; the call sits
  outside the handler `try` (`executor.py:233-234`). `llm/cli_backend.py:352-357` re-raises `TimeoutError` (not
  `CLIError`) after `s.max_run_minutes * 60` (`cli_backend.py:427`), i.e. 10 min for one web search. The crash
  then hits M1 (runs) or the generic "Something went wrong" in chat (`runtime/chat.py:207-214`).
  For model calls the gateway turns it into "The subscription CLI call failed unexpectedly" (`llm/gateway.py:212-214`),
  which does not say it timed out. The CLI semaphore wait (`cli_backend.py:523,538`, `CLI_MAX_CONCURRENT=2`) has no
  bound, so two hung calls stall every chat and agent for up to 10 min with no feedback.
- Fix: in `_run` convert `TimeoutError` to `CLIError("<CLI> took too long and was stopped. Try again.")`; give
  `web_lookup` its own short timeout (e.g. 120 s); in `_web_tool` also catch `Exception` → tool error; consider a
  per-call timeout of `remaining run time` rather than the full run budget.

**M3. Deep research job stuck forever on any non-LLM error**
- Evidence: `services/research.py:109-142` catches only `LLMError`; any other exception (DB, the M2 timeout via
  `run_loop`, `asyncio.gather` re-raising) leaves the job in `researching`/`comparing`/`writing`. It runs via
  `queue.spawn` (`tools/missions.py:151`, `runtime/queue.py:100-104`) which has no error callback, so the failure
  is only visible as "Task exception was never retrieved" at GC. The research chat card keeps polling.
- Fix: `except Exception` → `log.exception` + `_save(status="failed", error="Research stopped because of an internal
  error.")`. Add a done-callback in `queue.spawn` that logs exceptions (covers lessons, reviews, quality runs too).

**M4. One failing company or step aborts the whole scheduler tick (silently for some steps)**
- Evidence: `runtime/scheduler.py:223-227` loops companies with no per-company `try`; inside `_tick_company`
  `engines.route` (:243), `enqueue_run` (:255-266), `_fire_routines` (:273, only `RoutineError` caught at :310) and
  `_retry_failed_runs` (:276) are unguarded, so an error in company A skips every later company and the stale-run
  re-dispatch (:279-280). `outreach.dispatch_due_followups` (:271-272) and `watchers_svc.run_due` (:277-278) are
  wrapped in `contextlib.suppress(Exception)` with **no log line**, so their failures are invisible.
- Fix: per-company `try/except Exception: log.exception(...)`; replace the bare `suppress` with
  `try/except Exception: log.exception("follow-ups failed")` etc.

**M5. One bad watcher stops every watcher after it, silently**
- Evidence: `services/watchers.py:62-64` (`urlparse` outside the `try`) and `:86-89` catch only `httpx.HTTPError`;
  `httpx.InvalidURL` is not a subclass (verified: `https://[::1` / a tab in the host raise `InvalidURL`;
  `urlparse("https://[::1")` raises `ValueError`). In `run_due` (`watchers.py:161-164`) the exception aborts the loop
  before `commit_and_wake`, so `last_checked_at` is never saved: the same watcher fails first every minute and the
  rest are never checked. The scheduler swallows it without logging (M4). URL validation is only a prefix check
  (`api/watchers.py:52-53`, `tools/missions.py:116`, the latter fed by the Chief LLM).
- Fix: in `fetch_text` catch `(httpx.HTTPError, httpx.InvalidURL, ValueError)` → `WatcherError("That address isn't a
  valid web address.")`; wrap each `check` in `run_due` in its own `try` that stores `last_error`.

**M6. Telegram polling stops while a voice note is transcribed; no timeout on whisper**
- Evidence: `services/telegram.py:440` awaits `handle_update` inline; the voice branch (`telegram.py:359-371`)
  awaits download + `voice_svc.transcribe`, which holds a global lock and runs `faster-whisper` in a thread with no
  timeout (`services/voice.py:56-58`); first use downloads the `small` model (`config.py:77`) inside that call
  (`voice.py:30-32`).
- Why it matters: during the first voice note (model download) or a long one, approval buttons and every other
  Telegram message wait; a hung download blocks the bot indefinitely.
- Fix: run the voice branch in a background task like `_chief_chat` (`telegram.py:424-426`), wrap `to_thread` in
  `asyncio.wait_for(..., 180)`, and pre-download the model at startup or on the Settings page.

**M7. Redis client has no socket (read) timeout**
- Evidence: `services/redis.py:68` sets only `socket_connect_timeout=2`. In worker mode every `/api` request calls
  `ratelimit.hit` (`main.py:112` → `services/ratelimit.py:113-120`); its circuit breaker only trips on an exception,
  and a half-open or stalled Redis never raises without `socket_timeout`.
- Fix: `Redis.from_url(..., socket_connect_timeout=2, socket_timeout=2, health_check_interval=30)`; the pub/sub relay
  (`runtime/events.py:395-397`) should use its own client without `socket_timeout` (blocking `listen`).

**M8. Routine webhook secret is written to the uvicorn access log**
- Evidence: `api/routines.py:140` `POST /hooks/{token}`; uvicorn runs with its default access log
  (`backend/Dockerfile:39`, no `--no-access-log`), which logs the full path at INFO.
- Fix: accept the token in a header (`X-Routine-Token`) and keep the path token for compatibility, or add a logging
  filter on `uvicorn.access` that masks `/hooks/<token>`.

**M9. Many components show an endless skeleton when the API fails**
- Evidence: SWR runs with `shouldRetryOnError: false` (`components/providers.tsx:12`), and these render
  `if (!data) return <Skeleton/>` without checking `error`: `app/(app)/routines/page.tsx:41-42,120-121`,
  `components/agents/agent-work.tsx:124-127`, `components/budget/usage-analytics.tsx:17-18`,
  `components/runs/run-timeline.tsx:21-22`. (Pages such as `deliverables/[id]/page.tsx:51` and
  `projects/[id]/page.tsx:24-27` do it right.)
- Fix: a small shared `<LoadError error={error} onRetry={mutate}/>` and `if (error) return <LoadError…/>` before the
  skeleton check in each SWR consumer.

### LOW

**L1. Anthropic connect timeout raised from 5 s to 600 s**
- Evidence: `llm/gateway.py:89` `AsyncAnthropic(..., max_retries=2, timeout=600)`; a float sets every httpx timeout
  incl. connect (the SDK default is `Timeout(connect=5.0, read=600, ...)`, checked in the installed SDK 1.13;
  Needs verification on the locked 2.14.0). With 2 retries a black-holed network can hang one call ~30 min, past
  the 10-minute run limit (checked only between calls, `runtime/agent_loop.py:108`).
- Fix: `timeout=httpx.Timeout(600, connect=10)`.

**L2. Raw CLI / API / library error text reaches users**
- Evidence: `llm/cli_backend.py:327-329` ("The Claude Code CLI call failed: <last stderr line>"),
  `llm/gateway.py:193-194` ("Claude rejected the request: <API message>"), `services/mcp.py:131-137` (raw
  exception text, may include the server URL), `rag/store.py:68-73` (raw exception into `KnowledgeDoc.error`, e.g.
  Hugging Face download errors), `tools/outreach.py:176` (SMTP exception text), `tools/outreach.py:110,129` and
  `services/channels.py:304` (remote body text). None are stack traces and most are useful to the Board, but they
  are not plain language.
- Fix: keep the raw text in the log; show a short mapped message (offline/model download/auth/limit) and put the
  detail behind "details".

**L3. Telegram/Slack/Discord handlers fail silently for the user**
- Evidence: `services/telegram.py:441-442` logs a crashed update but sends nothing back; `_chief_chat` runs as a bare
  task (`telegram.py:424-426`) so a DB or send error is never logged until GC; Slack/Discord handlers are bare
  tasks too (`services/channels.py:272-274,355-357`); `channels.notify_forever` swallows errors with no log
  (`channels.py:440-441`).
- Fix: wrap each handler: `except Exception: log.exception(...); await send(chat, "Something went wrong. Try
  again.")`; add a logging done-callback to these tasks.

**L4. Frontend error mapping gaps**
- Evidence: `frontend/src/lib/api.ts:26-33` FastAPI 422 bodies (`detail` is a list) become "Request failed.";
  `api.ts:61-63` `streamPost` ignores the 5xx mapping used by `api()`; `api.ts:81-83` reports an exception thrown
  by the caller's `onEvent` as "The connection dropped"; there is no global 401 handler after the first load
  (only `components/shell/app-shell.tsx:44`), so an expired session shows "Please log in." text in place.
- Fix: map 422 to the first `detail[].msg` (or "Some fields are invalid"), reuse one `messageFor(res, data)` in both
  helpers, and redirect to `/login` on 401 via SWR `onError`.

**L7. Download errors open a raw JSON / "Internal Server Error" page**
- Evidence: downloads are plain links (`app/(app)/deliverables/[id]/page.tsx:86-94`, `components/chat/cards.tsx:51`,
  `app/(app)/knowledge/page.tsx:126`); the endpoint raises `HTTPException(500, "This deck is damaged.")`
  (`api/tasks.py:322-325`) and lets export exceptions (`services/export.py`) through as a bare 500.
- Fix: download via `fetch` + blob with a toast on error, or return a small HTML error page for these routes.

**L8. Knowledge search API gives a generic 500 when the embedding model can't load**
- Evidence: `api/knowledge.py:99-102` calls `store.search` with no `try`; `rag/store.py:100-101` loads/downloads the
  e5 model on first use (`rag/embeddings.py:135-152`). Offline servers get "Something went wrong on the server."
- Fix: catch it and return 503 "The search model couldn't load (no internet on first use?). Set EMBEDDINGS=hash or
  try again."

### Checked and fine
- No FastAPI exception handler overrides and no `debug=True` (`main.py:104`): unhandled errors return Starlette's
  plain "Internal Server Error" (no stack trace), which `lib/api.ts:30-32` maps to plain language.
- `HTTPException(400, str(exc))` sites in `api/*` only wrap the app's own user-facing errors (`AgentRuleError`,
  `TaskRuleError`, `RoutineError`, `TemplateError`, `ApprovalError`, `FileRejected`, `EngineError`, `McpError`,
  `SkillError`), all written as plain sentences.
- Chat SSE (`api/chats.py:148-163`) sends keepalives and always ends with `done` (crash path `runtime/chat.py:207-214`
  sends a plain message); Activity SSE (`api/activity.py:28-41`) stops on disconnect.
- Approvals: a crashing handler is caught and stored as "The action failed due to an internal error."
  (`services/approvals.py:156-163`); tool crashes in runs become "<tool> failed due to an internal error."
  (`runtime/executor.py:264-266`).
- Login/API-down at first load: `components/shell/app-shell.tsx:40-70` shows the message plus "Try again".

**L5. Redis relay leaks a pub/sub connection per reconnect**
- Evidence: `runtime/events.py:393-404` creates a new `pubsub()` each loop without closing the old one.
- Fix: `async with get_redis().pubsub() as pubsub:` (or `await pubsub.aclose()` in `finally`).

**L6. Discord reconnects without backoff on op 7/9; fixed 10 s retry for Slack/Discord/Telegram**
- Evidence: `services/channels.py:358-359` breaks and reconnects immediately; `:277-279`, `:364-366`,
  `services/telegram.py:445-450` retry every 10 s forever (a revoked token logs a warning every 10 s).
- Fix: exponential backoff capped at ~5 min; on an auth error raise an `alert` once.

## External integrations

| Integration | Where | Timeout | Retry | Friendly error |
|---|---|---|---|---|
| Anthropic API | `llm/gateway.py:89,236-249` | ✅ (600 s; connect too long, L1) | ✅ SDK, 2 retries on 408/429/5xx/conn | ✅ (`_plain_error`, :181-199) |
| Claude / Codex CLI | `llm/cli_backend.py:332-358,427,482` | ✅ but = whole run (M2) | ✅ fallback engine once on plan limit (`gateway.py:297-313`) | ⚠️ timeout unmapped; stderr tail shown (M2, L2) |
| Engine status / login CLIs | `services/engines.py:185-196,247-258` | ✅ 30 s | N/A | ✅ |
| http_request tool | `tools/external.py:51-55` | ✅ 20 s | N/A (external action) | ✅ |
| LinkedIn webhook | `tools/external.py:74-80` | ✅ 20 s | N/A | ✅ (URL logged, H2) |
| WhatsApp Cloud API | `tools/outreach.py:81-92` | ✅ 20 s | N/A | ✅ |
| WhatsApp webhook | `tools/outreach.py:104-111,123-129` | ✅ 20 s | N/A | ⚠️ remote body text (L2) |
| Inbound WhatsApp webhooks (Board path) | `api/integrations.py:66-138` | ❌ waits for the whole chat turn (H4) | ❌ redeliveries not deduped (H4) | ⚠️ 500 on reply failure (H4) |
| SMTP | `tools/outreach.py:149-176` | ✅ 20 s | N/A | ⚠️ raw exception text (L2) |
| Claude Code routine fire | `tools/claude_code.py:29,72-90` | ✅ 30 s | N/A (no idempotency key, correct) | ✅ |
| Telegram Bot API | `services/telegram.py:61,65-77,429-450` | ✅ 70 s (poll 50 s) | ✅ loop, fixed 10 s | ✅ (token logged, H2) |
| Slack Socket Mode | `services/channels.py:218-224,259-279` | ✅ 20 s HTTP, ws lib defaults | ✅ loop, fixed 10 s | ⚠️ silent to user (L3) |
| Discord gateway | `services/channels.py:294-366` | ✅ 20 s HTTP, ws lib defaults | ✅ loop (no backoff on op 7/9, L6) | ⚠️ silent to user (L3) |
| Watchers (page/RSS) | `services/watchers.py:35,62-92` | ✅ 10 s robots / 20 s page | N/A (next interval) | ⚠️ InvalidURL escapes (M5) |
| MCP servers | `services/mcp.py:35-36,140-195` | ✅ 30 s connect / 120 s call | N/A (connect per call) | ⚠️ raw exception text (L2) |
| Embeddings model download | `rag/embeddings.py:135-152` | ⚠️ HF hub defaults only | ❌ | ⚠️ raw text in doc error (L2) |
| faster-whisper | `services/voice.py:24-66` | ❌ (M6) | N/A | ✅ |
| Redis | `services/redis.py:68`, `ratelimit.py`, `events.py` | ⚠️ connect only (M7) | ✅ breaker / relay loop | N/A |

## Background loops

| Loop | Survives exceptions | Notes |
|---|---|---|
| `scheduler.run_forever` (`runtime/scheduler.py:320-328`) | ✅ logs | per-company isolation missing (M4) |
| arq `heartbeat_tick` / `drain_agent` (`worker.py:23-32`) | ✅ arq + `drain` catch | crash path skips retries (M1) |
| `events.relay_from_redis` (`runtime/events.py:391-404`) | ✅ | pub/sub leak (L5) |
| Telegram `run_forever` / `notify_forever` (`services/telegram.py:185-193,429-450`) | ✅ logs | polling blocked by voice (M6) |
| Slack / Discord / channel notify (`services/channels.py:259-279,329-366,436-441`) | ✅ | notify swallows silently (L3) |
| Chat turn task (`runtime/chat.py:204-216`) | ✅ logs, message marked error | Run row left `running` (H1) |
