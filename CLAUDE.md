# CLAUDE.md — LA Agent HQ

ChatGPT-style chat with a **Chief** agent that hires, manages and runs other agents 24/7 for **Lets Automation** (Surat). Full spec: [BUILD_PROMPT.md](BUILD_PROMPT.md). Work **phase by phase**; stop after each phase and wait for "next phase".

Sibling project `../la-agent-office` (the earlier FastAPI/SQLite office app) is separate and still in use. Reuse its tested logic where it fits (budget guard, RAG chunking, lead dedupe, docx export).

## Hard rules (never break)
1. Claude access = **`ANTHROPIC_API_KEY` only** via the official `anthropic` SDK. Never read/use Claude.ai / Claude Code OAuth tokens or `~/.claude` credentials in app code.
2. Secrets only in `.env` (git-ignored). Ship `.env.example`. Never log secrets.
3. One LLM gateway (`backend/app/llm/gateway.py`): logs tokens + cost per agent/task; refuses when the agent budget or company `MONTHLY_BUDGET_USD` is used up. Prices in `config/pricing.yaml`.
4. Models from env: `MODEL_CHIEF`, `MODEL_WORKER`, `MODEL_CHEAP`; each agent stores its own model.
5. Board control: hires need approval (`AUTO_APPROVE_HIRES=false`); every **external** action (send WhatsApp/email, post, push code, spend money, write-API calls) goes to Approvals. Read-only tools run freely. Kill switch per agent and company-wide (`Company.paused`).
6. Heartbeats make **no LLM call** unless the agent has inbox items, assigned tasks, or a due duty.
7. Limits (configurable): 15 agents, 25 tool steps/run, 3 hierarchy levels, 10 min/run.
8. Lead research: public business info only; no personal data, no login/captcha bypass, respect robots.txt.
9. Internal users only (admin + 3 staff, `MAX_USERS=4`). No public sign-up.

## Run
**Docker (normal way):**
```bash
cp .env.example .env     # set SESSION_SECRET, POSTGRES_PASSWORD (+ DATABASE_URL password), ANTHROPIC_API_KEY
docker compose up -d --build
docker compose exec api python /app/scripts/create_user.py add --name "Founder" --email you@x.com --role admin
# open http://localhost:3000   (API on http://localhost:8100, docs at /api/docs)
```
**Without Docker (dev / tests):**
```bash
cd backend && python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest                              # SQLite in-memory + fake Redis; no network
# run against Postgres/Redis from compose:  docker compose up -d postgres redis
.venv/Scripts/alembic upgrade head && .venv/Scripts/uvicorn app.main:app --port 8100 --reload
.venv/Scripts/arq app.worker.WorkerSettings
cd ../frontend && npm install && npm run dev                # http://localhost:3000 (proxies /api -> :8100)
```

## Layout / conventions
- `backend/app`: `main.py` (app factory, origin-check CSRF middleware, first-run setup: Company row + starter agents), `config.py`, `db/` (async SQLAlchemy 2; aware-UTC `DateTime(timezone=True)`; naming convention for constraints), `models/`, `api/` (routers; `deps.current_user` / `admin_user`), `services/` (auth, redis, files, seed), `worker.py` (arq; `heartbeat_tick` cron every minute). Later: `rag/`.
- **LLM:** `llm/gateway.py` is the only caller of Claude: `stream()` / `complete()` check kill switch + company/agent monthly budget (refuse with `BudgetExceeded`), stream via `client.beta.messages.stream` (adaptive thinking, hidden; `output_config.effort` from `LLM_EFFORT`; `fallbacks: "default"` on Opus/Sonnet 5.5), then write an `LLMUsage` row with cost from `config/pricing.yaml` (`llm/pricing.py`). Errors become plain-language `LLMError`. Budget months are IST. All timestamps use `db.base.AwareDateTime` (stored UTC, always returned tz-aware, also on SQLite).
- **Runtime:** `runtime/agent_loop.run_loop` = manual tool loop (append-only history, all tool results in one user turn, `pause_turn` continuation, MAX_TOOL_STEPS / MAX_RUN_MINUTES). `runtime/executor.py` validates tool input (pydantic) + agent allowlist. `runtime/context.py` = cached stable system prefix + volatile tail. `runtime/chat.py` runs a chat turn as a background task (survives tab close, flushes partial text every 2 s) and relays events over SSE (`text`, `step`, `card`, `done`, `title`).
- **Tools:** `tools/base.py` registry: `Tool(name, input_model, side_effect=read|write|external, handler, status)`; `web_search`/`web_fetch` are Anthropic server tools (`*_20260209` on Opus/Sonnet 5.x, basic versions otherwise). Agents list allowed tool names in `Agent.tools`.
- **Agents & hiring:** `services/agents.py` holds every agent rule (MAX_AGENTS, MAX_HIERARCHY_DEPTH counted from the Board = 0, no cycles, model tiers `chief|worker|cheap` -> env models, tool names must be registered, cron validated) via `AgentSpec` + `AgentRuleError`; `notify()` drops `InboxItem`s. `services/hiring.py`: propose (validates, auto-approves if `AUTO_APPROVE_HIRES`) / approve (optional edits) / reject; approval onboards the new agent + tells the proposer via inbox. Tool modules register in `tools/all.py` (imported by `runtime/executor.py` and `main.py`; never from `tools/__init__`, to avoid import cycles). Org tools: `hire_agent`, `pause_agent`, `update_agent_instructions` (`tools/org.py`). Chat cards: `{"kind": "hire", "hire_id"}` rendered by `components/chat/cards.tsx` with live state.
- **Work & runs:** `models/work.py` = Goal (goal/project tree under the company mission), Task (status backlog→todo→in_progress→review→done | blocked; `created_by` "user:<id>"/"agent:<id>"; `conversation_id` = chat it came from), TaskComment, Deliverable (markdown/link/dataset; `services/export.py` → docx/xlsx), Run. `services/tasks.py` = create/assign/set_status/add_comment/goal_chain/can_assign (Chief assigns anyone; others only down their reporting line). Results (review/done/blocked) and comments notify the other side's inbox.
- **Waking agents:** `services.agents.notify()` adds an InboxItem and marks the agent in `db.info["wake"]`; always finish with `runtime.queue.commit_and_wake(db)` (commit, then `enqueue_run(agent, "inbox")`). `enqueue_run` dedupes identical queued runs and enforces MAX_RUNS_PER_HOUR. RUN_MODE=inline: per-agent asyncio drain task (one run at a time per agent, `_again` flag closes the enqueue/finish race); RUN_MODE=worker: arq job `drain_agent` with `_job_id=drain:<agent>` (`keep_result=0`). Tests: `await queue.wait_idle()`.
- **Runner** (`runtime/runner.py`): one task per run (newest unread assignment; heartbeat also picks the oldest open task), plus all other unread inbox items; nothing to do → `skipped`, no LLM call. Brief includes the goal chain + comments. If the agent forgets `task_update`, its final text is filed as the result (status review). Failed run → comment, task stays open. Runs report into the originating chat via `report_to_board` (`services/board.py`; otherwise an "Updates from <agent>" chat per admin). Chat turns are Runs too (trigger `chat`, `ToolContext.live_chat=True`).
- **Events:** `runtime/events.publish()` → in-process subscribers; in worker mode the worker publishes to Redis (`hq:events`) and the API relays (`relay_from_redis`, started in the lifespan). `/api/activity/stream` = SSE for the Activity page (`run_started`, `run_step` with input/output previews, `run_finished`, `approval_created/decided`, `company_paused/resumed`).
- **Heartbeats** (`runtime/scheduler.tick`): each minute (IST cron, `croniter.match`): due duty → `duty` run with the instruction as note; due heartbeat → `heartbeat` run ONLY if unread inbox or open assigned task (else nothing, not even a Run row); re-dispatches agents with stale queued runs. Inline mode: `scheduler.run_forever()` in the API lifespan (`SCHEDULER_ENABLED`, off in tests/e2e); worker mode: arq cron with a Redis NX per-minute lock. Kill switch = `Company.paused` (gateway refuses every call → running loops stop at the next step; runner skips; tick does nothing).
- **External actions:** tools with `side_effect="external"` are never executed by the agent: `runtime/executor` runs `pre_check` (e.g. http allowlist), then `services/approvals.submit` (Approval row + chat card + event). The Board approves (optionally editing string fields) → the tool's `handler` performs it → `executed|failed` + inbox notice to the agent; reject → notice. Current external tools: `http_request` (https + domain allowlist in `Company.settings_json.http_allowlist`), `post_linkedin` (`LINKEDIN_WEBHOOK_URL` or manual).
- **Alembic + custom types:** `alembic/env.py` renders `AwareDateTime` as `sa.DateTime(timezone=True)`; review autogenerated files for app imports.
- **Config files:** `config/pricing.yaml` (USD/MTok + web search fee), `config/company_template.yaml` (starter agents: model tier, manager, heartbeat cron, duties, tools, prompts).
- **Migrations:** Alembic (async env, `render_as_batch` so SQLite works too). Write migrations for every model change; `alembic check` must report no differences. Compose runs `alembic upgrade head` on api start.
- **Auth:** bcrypt (passwords >72 bytes pre-hashed), server-side `user_session` rows (only SHA-256 of the token stored), httpOnly `hq_session` cookie, SameSite=Lax, Secure in production. Unsafe methods with a foreign `Origin` → 403 (`ALLOWED_ORIGINS`). Login limited to 10/min per IP (in-process).
- **Frontend:** Next.js **16** (App Router, Turbopack). This version differs from older Next — read `frontend/node_modules/next/dist/docs/` before using an API (e.g. `middleware` is now `src/proxy.ts`). `cacheComponents` is off: the app is a client-rendered shell talking to FastAPI through `rewrites` (`/api/*` → `API_INTERNAL_URL`, baked at build). shadcn/ui uses **Base UI** (not Radix): triggers take a `render` prop, not `asChild`. `cn` comes from shadcn's `cn` package (via `@/lib/utils`).
- UI: `components/shell/*` (sidebar with chat history + approvals badge, mobile Sheet, user menu with theme switch), `components/chat/*` (ChatView, composer, Markdown, steps, cards), `components/agents/*` (AgentForm, HireReview/HireCard, status badge), `components/budget/*`, `components/empty-state.tsx`, `hooks/` (use-me, use-chats, use-agents), `lib/api.ts` (fetch wrapper → plain-language `ApiError`, `streamPost` SSE reader, `uploadFile`), `lib/types.ts`, `lib/format.ts`, `lib/cron.ts`. Data via SWR (global fetcher). Ctrl/Cmd+K = new chat. Org chart = `@xyflow/react` with our own tree layout. Use native `<select>` (`selectClass`) for simple pickers; a link styled as a button = `buttonVariants()` on `<Link>` (Base UI `Button render={<Link/>}` logs a nativeButton error). Chart colours are CSS tokens `--chart-series`, `--status-*` (validated with the dataviz palette checker).
- Tests: backend pytest (`asyncio_mode=auto`), a per-test SQLite **file** (real concurrent connections, like Postgres) via `db.session.set_engine`, `FakeRedis`. Anthropic is always the scripted `tests/fakes.FakeAnthropic` (autouse `llm` fixture; `.script(...)` FIFO, `.script_for(agent, ...)`, `.respond_as(agent, fn)`; inspect `.calls` / `.calls_for(agent)`; reusable behaviours `worker()`, `chief_reviewer`). Concurrent agents → script per agent, never by global order. `company` fixture seeds the starter agents.
- UI smoke test: `cd frontend && npm run e2e` (Playwright; starts `backend/tests/e2e_server.py` on :8101 with a fake Claude + `next dev` on :3001 with `NEXT_DIST_DIR=.next-e2e`; screenshots in `frontend/test-results/screens/`).

## Defaults chosen
- New folder `la-agent-hq/` (not replacing la-agent-office); Docker Desktop for local Postgres/Redis; phase-by-phase pace (founder's answers, 2026-10-12).
- Host ports: web **3000**, api **8100** (8000 is used by la-agent-office), Postgres 5432 and Redis 6379 bound to 127.0.0.1.
- Dev machine has Python 3.11; code targets ≥3.11, images use 3.12. Node 24.
- Single `Company` row created on first start (name from `COMPANY_NAME`, default mission from spec).
- Users get `active` flag (deactivate instead of delete).
- Agent table + starter-company seeding arrived in Phase 1 (the Chief must exist to chat). Chats are private per user. Chat titles come from MODEL_CHEAP (falls back to the first words).
- Uploads: pdf/docx/xlsx/csv/txt/md/json + images, max 20 MB; text is extracted at upload (capped at 200k chars, marked as truncated) and inlined into the user turn; images go as image blocks. Stored under `FILES_DIR/uploads/YYYY/MM/<random>`.

## Phase status
- [x] **Phase 0 — Foundation**: monorepo, compose (postgres+pgvector, redis, api, worker, web), Alembic 0001, auth + users script, app shell (sidebar, dark mode, mobile drawer, empty states), `/health`. 14 backend tests; frontend lint + typecheck + production build pass.
- [x] **Phase 1 — Chat with the Chief**: gateway (budget guard, usage ledger, pricing), streaming chat (SSE, Markdown/code/tables, steps, copy, regenerate, rename/delete), file upload with text extraction, Budget page (hero, daily chart, per agent/model), company settings API. 25 backend tests + Playwright smoke.
- [x] **Phase 2 — Agents, Org chart, Hiring**: HireRequest + InboxItem (migration 0003), agents API (CRUD, rules, tool/model catalogs), hire tool + approval flow with inline chat cards, Agents page + profile tabs, React Flow org chart with drag-to-reparent, Approvals page (hires), chat with any agent. 35 backend tests + 2 Playwright flows (E2E fails on any browser console error).
- [x] **Phase 3 — Goals, Tasks, Delegation**: goals/tasks/comments/deliverables/runs (migration 0004), run queue (inline + arq worker), runner, task tools (goal_create, task_create/assign/update/comment/list, save_deliverable, report_to_board, ask_board), tasks/goals/deliverables/runs API with docx/xlsx export, Kanban (dnd-kit) + list + goal tree, task & deliverable pages, task/deliverable/question chat cards, agent Tasks/Runs tabs. 44 backend tests + 3 Playwright flows.
- [x] **Phase 4 — Runtime: heartbeats, tools, approvals, live activity**: scheduler (inline + arq cron), external-action gate + Approvals queue with edit/approve/reject and chat cards, http_request/post_linkedin, live Activity (SSE), run logs with step input/output, Settings (kill switch, company, HTTP allowlist, users, system info), paused banner, agent inbox + run-now. 57 backend tests + 4 Playwright flows.
- [ ] Phase 5 — Memory & Knowledge
- [ ] Phase 6 — Business tools
- [ ] Phase 7 — Claude Code bridge
- [ ] Phase 8 — Deploy & harden

## Known issues / not yet verified
- `docker compose up` not yet run on this machine (Docker Desktop being installed). Verified instead: migrations up/down/up + `alembic check` on SQLite, live login flow through the Next.js proxy, production build.
- `.env` on the dev machine still has the placeholder `ANTHROPIC_API_KEY`, so no real Claude call has been made yet; all LLM paths are verified with the fake client (unit + Playwright). First real call should confirm the request shape (`fallbacks`, `output_config.effort`, `web_search_20260209`).
- Login rate limit is per-process memory; move to Redis when the API runs multiple workers.
