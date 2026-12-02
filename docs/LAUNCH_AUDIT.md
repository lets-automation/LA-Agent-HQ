# LA Agent HQ — Pre-launch audit (2026-12-01)

Written for: the founder deciding when LA Agent HQ goes live on the VPS, and whoever fixes the items below.
Method: `SKILL.md` (pre-launch-audit). Phases 0–2 and 4 run directly; Phase 3 by 8 parallel read-only auditors whose
full reports (with file:line evidence for every item) are in `.claude/audits/*.md`. Every BLOCKER and HIGH below was
re-checked against the code before it went into this file. Nothing was fixed yet.

## 1. Verdict: **READY WITH FIXES**

It builds, all tests pass, it boots cleanly and every page works, but **4 blockers must be fixed first** (a crash
on one page, chats that lock after a restart, private chats readable by staff, approvals that can send twice). Each
is a small, contained change; together about a day of work, then re-run Phase 1.

## 2. Blockers (fix before launch)

| # | Problem (plain words) | Evidence | Fix |
|---|---|---|---|
| B1 | **An agent's Memory tab crashes** as soon as a 👎-with-comment has turned into a lesson, and with no error page the whole screen goes blank. | Backend saves `source="feedback"` (`backend/app/services/quality.py:75`); the UI only knows human/agent/lesson (`frontend/src/components/knowledge/memory-notes.tsx:23,28,92`) | Add `feedback` to the type + icon map; add app error pages (see H1). |
| B2 | **A restart during a reply locks that chat for good** (every send/regenerate → "busy", on web, Telegram, Slack, Discord, WhatsApp), and interrupted runs stay "running" forever (agent shows *working*, missions never finish). Every deploy with `scripts/update.sh` risks this. Found independently by 4 auditors. | Busy check `backend/app/api/chats.py:166-178`; nothing resets `streaming` messages or `running` runs on startup (`backend/app/main.py` lifespan, `backend/app/runtime/runner.py:156`, `backend/app/worker.py:47`). Live DB today: 0 stuck (lucky). | On API/worker start: mark `streaming` messages `error` ("Interrupted by a restart — press regenerate") and stale `running` runs `failed` (retryable), using the existing self-healing retry. |
| B3 | **Staff can read the founder's private chats through any agent.** The `history_search` tool (every agent has it) searches all of that agent's chats, not just the asking person's; `/api/runs` also shows other users' chat answers and tool steps. | `backend/app/tools/learning.py:96-99` (filters `Conversation.agent_id` only); `backend/app/runtime/chat.py:164`, `backend/app/api/tasks.py:360-375` | Filter chat hits by `Conversation.user_id == ctx.user_id` (and none outside a live chat); hide chat-run details in `/api/runs` from anyone but the chat's owner. |
| B4 | **An approved WhatsApp/email/routine can be sent twice** (double-click, or approving in Telegram and the web at the same moment) — a duplicate message to a real client. | `backend/app/services/approvals.py:43-62`: checks "pending", performs the action, commits later; no row lock / atomic claim | Atomically claim first: `UPDATE approval SET status='executing' WHERE id=:id AND status='pending'` (rowcount 1 or refuse), then perform. |

## 3. High (fix this week)

| # | Problem | Evidence | Fix |
|---|---|---|---|
| H1 | No error page, not-found page or global error page in the web app: any render bug blanks the whole app. | `frontend/src/app/` has no `error.tsx`, `global-error.tsx`, `not-found.tsx` | Add the three files with a plain message + "Reload" / "Go home". |
| H2 | **The Telegram bot token would be written to the logs** on every call once Telegram is connected (breaks hard rule 2). Webhook URLs with secrets are logged the same way. Not leaked yet (0 lines in today's logs; Telegram isn't connected). | Token in the URL `backend/app/services/telegram.py:71,335`; root logger INFO `backend/app/main.py:52`; httpx logs URLs at INFO | Set `httpx`/`httpcore` loggers to WARNING (one line in `main.py` and `worker.py`). |
| H3 | **Codex engine could read the app's secrets.** The Codex CLI runs as the same user as the API with a read-only sandbox (reads allowed), and `/proc/1/environ` (all `.env` secrets) is readable by that user. A prompt-injected page could make Codex read and repeat them. The Claude CLI has no shell tool, so it isn't affected. | `backend/app/llm/cli_backend.py:445`; verified in the container: uid 1000 can read `/proc/1/environ` (4 secret names) | Run the CLI as a separate low-privilege user (or `bwrap`/no-proc mount), or disable Codex's shell tool; until then prefer the Claude engine. |
| H4 | **Scheduled duties can silently not run** (e.g. the 21:00 Board brief): the worker allows only 4 jobs, agent runs can hold them up to 60 min, and a late tick checks the wrong minute. Only 4 of 15 agents can work at once. | `backend/app/worker.py:47-50` (`max_jobs = 4`), `backend/app/runtime/scheduler.py:58` (uses current minute) | Raise `max_jobs` (e.g. 20), and make the tick catch up on missed minutes since the last tick. |
| H5 | **A phone photo over 5 MB breaks that chat permanently** (uploads allow 20 MB; images go to the model as-is and the history resends them every turn). | `backend/app/services/files.py:115-118`; upload limit 20 MB | Downscale images (Pillow) to ≤ 1568 px / < 5 MB at upload. |
| H6 | **Downloads of deliverables with Gujarati/Hindi titles fail (500).** | `backend/app/api/tasks.py:314,341` (`isalnum()` keeps non-Latin letters; HTTP headers must be Latin-1) | Use `filename*=UTF-8''<percent-encoded>` plus an ASCII fallback. |
| H7 | **WhatsApp webhooks run the whole chat turn inside the request** (up to 10 min) and answer 500 on failure, so Meta re-sends → duplicate answers and duplicate model calls. | `backend/app/api/integrations.py:73,130-137` | Reply 200 immediately; process in the background (dedupe by message id already exists for leads). |
| H8 | **Restoring a backup fails after an update that added tables** — exactly the documented rollback path. | `scripts/restore.sh:21` (`pg_restore --clean` into the live schema); `scripts/rollback.sh:4-5` | Restore into a fresh database (drop/recreate `hq`, then restore); rehearse once on the VPS. |
| H9 | **Web pages hide load errors**: ~30 views show an endless skeleton or a false empty state when the API fails (Approvals can say "Nothing to approve", the sidebar "No chats yet"). | `frontend/src/app/(app)/approvals/page.tsx:13` (actions error ignored), `.claude/audits/frontend-ux.md` H2/H3 | Show an error + Retry wherever `useSWR` `error` is set (small shared component). |
| H10 | **Delete happens on one tap with no confirmation** for tasks, leads, routines, watchers, knowledge docs, memory notes, checks, connected apps. | `.claude/audits/frontend-ux.md` H4 (file:line per item) | Reuse the existing AlertDialog confirm. |
| H11 | **Dialogs don't fit phones**: tall forms (Add lead, Routine, Watcher, Edit approval) push Save off-screen. | `frontend/src/components/ui/dialog.tsx` (no max-height/scroll) | `max-h-[90dvh] overflow-y-auto` on `DialogContent`. |
| H12 | **Long-lived live feeds hold a database connection each** (Activity and chat streams), with the default pool of 5+10 — a few open tabs can exhaust it. | `backend/app/api/activity.py:23` (`current_user` → `get_db` held for the stream) | Resolve the user, close the session, then stream. |

## 4. Medium / Low (after launch)

Full lists with evidence in `.claude/audits/`. The most useful ones:

**Security / config:** watchers can fetch internal/metadata addresses and the Chief creates them without approval
(security M2) · subscription `web_fetch` opens any URL without approval (M6) · hard rule 1 isn't enforced in code: a
client company's key variable can be set to `ANTHROPIC_API_KEY`, MCP `${VAR}` can name any secret, client companies
use the founder's WhatsApp/SMTP/routine (M4/M5/M7, config M3) · no Content-Security-Policy (config M1) · prod compose
doesn't force `APP_ENV=production` (M2) · `/api/docs` public in production (M4) · no guard on the example Postgres
password (M5) · routine webhook tokens in access logs · `--forwarded-allow-ips '*'` · Redis without password ·
backups world-readable · 7 settings missing from `.env.example`.

**Reliability:** crashed runs skip self-healing and lose inbox items (error M1) · subscription web-lookup timeout
crashes the run (M2) · deep research stuck on non-LLM errors (M3) · one failing company/watcher aborts the scheduler
tick (M4/M5) · Telegram polling pauses during voice transcription (M6) · Redis client has no read timeout (M7) ·
mission can stall when two steps finish together (bugs M2) · big attachments eventually exceed the context (M3) ·
budget-exhausted runs re-alert every heartbeat (M5) · `ingest_knowledge.py` ignores company (database M8, needs
verification) · backups only on the VPS, no off-site copy (database M7).

**Performance:** no prompt caching on message history (API engine cost; $0 on subscriptions) · budget/analytics
load a whole month of usage rows every 30–60 s · chat polls the full conversation every 10 s · PDF/Office parsing
and file generation block the event loop · `run.created_at` and budget queries need indexes · N+1 in some lists.

**Frontend/UX:** no per-page titles · hover-only menus invisible to keyboard users · chat header hidden on mobile ·
slides preview as raw JSON · double submits · Skills editor drops unsaved edits · raw cron expressions in forms ·
no app icon/manifest for "Add to Home Screen" · small touch targets.

**Dependencies:** the dev venv runs older versions than the image (anthropic 1.13 vs 2.14, pypdf 6 vs 7…) because the dev install skips `-c requirements.lock` — but the full suite was run today inside the production image on the shipped versions: **159 passed**, so only the dev setup needs fixing · 0 known vulnerabilities (npm 746 packages, pip-audit 93 packages) · lock/requirements changes are
uncommitted (HEAD's lock lacks pptx/whisper/OTel) · `redis` client pinned to 5.x by `arq` (maintenance-only) · base
images float and `update.sh` never pulls patches · no Python audit in CI.

## 5. Feature completeness (Phase 2)

✅ = works end to end (UI → API → DB → back) in tests/e2e and/or verified live · ⚠️ = built and tested with fakes,
not yet run against the real outside service · ❌ = missing.

| Feature | Status | Evidence / note |
|---|---|---|
| Chat with the Chief or any agent (streaming, uploads, regenerate, 👍/👎) | ✅ | e2e flow 1; live on the Claude plan (2026-11-30) — but see B1, B2, H5 |
| Chat projects, pin, move, archive, search | ✅ | e2e flow 8, `tests/test_projects.py` |
| Subscription engines (Claude / ChatGPT sign-in, plan limits, fallback) | ✅ | live round-trip on both CLIs (2026-11-30); plan guard observed holding at 90% |
| Budget + usage analytics + run timeline | ✅ | e2e flow 1, `tests/test_group_e.py` |
| Agents: hire approval, org chart, instructions/tools/memory/history/quality/work log | ✅ | e2e flows 2, 7; `tests/test_work.py` — Memory tab: B1 |
| Goals, tasks, kanban, deliverables, docx/xlsx/pptx/proposal export | ✅ | e2e flow 3 — non-Latin titles: H6 |
| Heartbeats, duties, checklists, self-healing retries, Needs attention | ✅ | tests; worker cap: H4 |
| Approvals (web) + kill switch | ✅ | e2e flow 4 — double-send: B4 |
| Live Activity feed | ✅ | e2e flow 4 |
| Knowledge (RAG), memory, lessons, skills, quality checks | ✅ | e2e flow 5, tests |
| Leads, CSV import/export, outreach drafts → approval | ✅ | e2e flow 6 |
| WhatsApp send/receive, follow-ups | ⚠️ | tests with fakes; needs `WHATSAPP_*` setup — H7 |
| Email (SMTP) | ⚠️ | tests; unconfigured sends say "NOT sent, copy manually" |
| Telegram bot (+ voice notes) | ⚠️ | tests; needs `TELEGRAM_BOT_TOKEN` — fix H2 first |
| Slack / Discord / WhatsApp Board channels | ⚠️ | tests; needs tokens |
| LinkedIn posting, Claude Code bridge | ⚠️ | tests; needs webhook / routine token |
| Connected apps (MCP) | ⚠️ | tests against an in-process server; no real server tried |
| Routines, watchers, missions, deep research | ✅ | tests; live 2-step mission (2026-12-01) |
| Multi-company + templates | ✅ | tests; verified on Postgres (create/isolate/delete) |
| OpenTelemetry tracing | ⚠️ | tests with an in-memory exporter; no real collector yet |
| Users, roles, company settings, system health | ✅ | tests, e2e flow 7 |
| Production deploy (Caddy HTTPS, backups, update/rollback/restore) | ⚠️ | configured, never run on a real VPS — H8 |

## 6. Go-live checklist (Phase 4)

| Item | Status | Note |
|---|---|---|
| Production domain, SSL, http→https | ⚠️ | Caddy auto-HTTPS + HSTS configured (`Caddyfile`); not yet run on a real domain. www redirect: add if you use www. |
| Error tracking + logging + uptime monitor | ❌ / ✅ / ❌ | Logs ✅ (rotated 5×10 MB); no Sentry-type error tracking (OTel is optional); no uptime monitor — add a free one on `/health`. |
| Database backup + tested restore | ✅ / ❌ | Nightly backups, 14 days ✅; restore never rehearsed and broken after schema changes (H8); no off-site copy. |
| Rate limits / cost caps on paid APIs | ✅ | Company + per-agent monthly budgets in the gateway, plan-limit guard, request rate limits, runs/hour cap. |
| Admin accounts secured, no default passwords | ✅ / ⚠️ | No default users; passwords typed at setup (bcrypt). Set `APP_ENV=production` and a real `POSTGRES_PASSWORD` (config M2/M5). |
| Email sending domain (SPF/DKIM) | N/A / ❌ | Only if SMTP outreach is used: verify SPF/DKIM for the sending domain first. |
| Privacy policy, terms, contact page | N/A | Internal tool, no public sign-up. |
| Analytics | N/A | Internal tool; built-in usage analytics cover AI use. |
| Rollback plan (revert a bad deploy in minutes) | ⚠️ | `scripts/update.sh` keeps the previous images, `scripts/rollback.sh` reverts them + migrations; untested on a VPS and the restore fallback is broken (H8). |

## Phase 1 — Make it run (hard gate): passed

| Check | Command | Result |
|---|---|---|
| Clean install (frontend) | `npm ci` | ✅ installed, 0 vulnerabilities |
| Clean install (backend) | `docker compose build api worker web` (pip install from requirements + lock) | ✅ exit 0 |
| Production build | `next build` (temp dist dir) · Docker images | ✅ exit 0 · ✅ exit 0 |
| Lint | `ruff check app tests` · `npm run lint` | ✅ clean · ✅ clean |
| Type check | `npx tsc --noEmit` · Python: none configured | ✅ · ⚠️ no mypy/pyright |
| Migrations | `alembic upgrade head && alembic check` (fresh DB) | ✅ "No new upgrade operations detected" |
| Backend tests | `pytest -q` (dev venv) · inside the production image on the shipped versions | ✅ 159 passed · ✅ 159 passed |
| Browser tests | `npm run e2e` (8 flows, fail on any console error) | ✅ 8 passed |
| Boot | `docker compose up -d` → health, alembic, logs | ✅ api healthy, DB at 0019, `/health` ok (db+redis), web /login 200, no error lines in api/worker/web logs |
| Live API sweep | every GET endpoint against the real Postgres data (110 calls, 8 agents, 15 runs) | ✅ 0 server errors, none slower than 3 s |
| Agent docs | `python scripts/check_agent_docs.py` | ✅ |

### Phase 2 — Incomplete-feature sweep

- `TODO|FIXME|HACK|XXX|NotImplemented`: one hit, `backend/app/services/channels.py:202` — abstract `Adapter.send`; all three subclasses implement it (`:226`, `:294`, `:379`). Not a gap.
- Placeholder text: only input placeholders (`example.com` in `frontend/src/app/(app)/settings/page.tsx:106`, `watchers/page.tsx:160`, `components/settings/connected-apps.tsx:224`) and a validation message (`backend/app/api/company.py:50`). Fine.
- Mock/fake data, `if (true)`, debug endpoints, `debugger`, `console.log`, stray `print()` in app code: none.
- Dead links/buttons: none found by grep; e2e flow 7 opens every page and every agent tab with zero console errors.

## 7. Fix plan (one commit each, blockers first; re-run Phase 1 after each batch)

1. B1 — Memory notes: handle `source="feedback"` + regression test.
2. H1 — `error.tsx`, `global-error.tsx`, `not-found.tsx`.
3. B2 — Startup sweep: interrupted replies → error + "regenerate", stale runs → failed/retry; test.
4. B3 — `history_search` scoped to the asking person's chats; `/api/runs` hides other people's chat runs; tests.
5. B4 — Atomic approval claim; concurrency test (two approvals at once → one send).
6. H2 — Quiet `httpx`/`httpcore` logs (no secrets in URLs logged); test that the token never appears.
7. H6 — UTF-8 download filenames; test with a Gujarati title.
8. H5 — Downscale uploaded images; test with a large image.
9. H4 — `max_jobs` up + catch-up of missed scheduler minutes; test.
10. H7 — WhatsApp webhooks answer at once, process in background; test.
11. H12 — Live feeds release the DB connection.
12. H9 / H10 / H11 — Error + Retry states, delete confirmations, scrollable dialogs.
13. Dev install with `-c requirements.lock` (CLAUDE.md run section) so local tests use the shipped versions.
14. H3 — Isolate the Codex CLI (separate user / no `/proc`) or turn its shell off.
15. H8 — Restore into a fresh database; rehearse backup → restore on the VPS.
16. Config before go-live: `APP_ENV=production` forced in prod compose, real `POSTGRES_PASSWORD`, `/api/docs` off in production, uptime monitor on `/health`.
17. Then Medium items by area (security hardening → reliability → performance → UX).

## 8. Fix status (2026-12-02)

The founder chose "fix everything". Each batch was re-checked (ruff, alembic check, full pytest, frontend lint/types,
all Playwright flows); regression tests live in `backend/tests/test_launch_fixes.py`.

**Blockers: all 4 fixed and tested.** B1 Memory tab (feedback notes + unknown sources render; e2e flow 7 creates one) ·
B2 restart recovery (`runtime/recovery.py`, startup + per-minute sweep; inbox items put back via `Run.inbox_ids`) ·
B3 private chats (`history_search` per person, `/api/runs` hides others' chat runs) · B4 atomic approval claim
(negative control: without it the test sees the WhatsApp go out twice).

**High: all 12 fixed.** H1 error/404/global-error pages · H2 no request URLs in logs (+ hook tokens redacted in uvicorn
and Caddy logs) · H3 app process non-dumpable (checked in the Linux image) · H4 worker slots + scheduler catch-up ·
H5 photo downscale · H6 UTF-8 file names · H7 WhatsApp webhook answers at once · H8 restore into a fresh DB (rehearsed on
a throwaway Postgres: old method fails, new one restores exactly) · H9 load errors with Retry (~30 views) · H10 confirm
before delete (10 places) · H11 dialogs scroll on phones · H12 live feeds release their DB connection (no automated
test: the test client buffers streams).

**Medium: done.** Hard rule 1 enforced in code (client key variable / MCP references can't name app secrets; imported
templates bring no commands or permissions; the founder's WhatsApp/email/LinkedIn/Claude Code refuse client
companies) · watchers and subscription web_fetch only reach public addresses (redirects checked) · web lookups capped at
3 min · scheduler steps isolated and logged · Redis timeouts · Telegram voice notes in the background with a limit ·
deep research never stuck · background job failures logged · budget-refused runs don't spam alerts; scheduled work
waits while the budget is used up · old chat attachments budgeted · stalled missions re-advanced · composite indexes
(migration 0021) + pool/statement timeouts · prompt-cache breakpoint on history (API engine) · production mode forced in
the prod compose, API docs off in production, example DB password refused, owner-only backups, missing settings
documented · Content-Security-Policy (web + API) · page titles · keyboard-visible menus · mobile chat header · slides
preview · double-submit guard · Skills editor keeps edits · new-task goal · mobile goals + touch drag · plain-language
schedules · duplicate IDs · help text.

**Still open (decided or not done yet):**
- Performance M1/M6/M7: budget pages and the runs list still load rows into Python; budget checks run per call (indexes added, no caching yet). Fine at 4 users; revisit if pages feel slow.
- Performance M2: the chat still refreshes every 10 s while open (kept on purpose: agents' reports show up quickly).
- Database M5 (some N+1 list queries), M6 (pgvector filters after the index), M9 (mission review lock is per process; the per-minute re-advance limits the impact).
- Security M6: on the subscription engines an agent can still fetch any *public* URL without approval (data could leave in a URL). Internal addresses are blocked. Accepted for now; revisit if agents read untrusted pages a lot.
- Dependencies: the updated lock files are not committed yet (nothing is committed until the founder asks); `redis` client stays on 5.x because `arq` requires it; base images aren't digest-pinned (update.sh now pulls patch releases).
- Off-site backup copy (database M7) and an uptime monitor: need the VPS / an outside service.
- Most LOW items in `.claude/audits/*.md`.
- Not verified on a real VPS: HTTPS, the backup/restore/rollback scripts end to end, Telegram/WhatsApp/Slack/Discord with real tokens.
