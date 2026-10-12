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
- `backend/app`: `main.py` (app factory, origin-check CSRF middleware, ensures the Company row), `config.py`, `db/` (async SQLAlchemy 2; aware-UTC `DateTime(timezone=True)`; naming convention for constraints), `models/`, `api/` (routers; `deps.current_user` / `admin_user`), `services/` (auth, redis), `worker.py` (arq; `heartbeat_tick` cron every minute). Later: `llm/`, `runtime/`, `tools/`, `rag/`.
- **Migrations:** Alembic (async env, `render_as_batch` so SQLite works too). Write migrations for every model change; `alembic check` must report no differences. Compose runs `alembic upgrade head` on api start.
- **Auth:** bcrypt (passwords >72 bytes pre-hashed), server-side `user_session` rows (only SHA-256 of the token stored), httpOnly `hq_session` cookie, SameSite=Lax, Secure in production. Unsafe methods with a foreign `Origin` → 403 (`ALLOWED_ORIGINS`). Login limited to 10/min per IP (in-process).
- **Frontend:** Next.js **16** (App Router, Turbopack). This version differs from older Next — read `frontend/node_modules/next/dist/docs/` before using an API (e.g. `middleware` is now `src/proxy.ts`). `cacheComponents` is off: the app is a client-rendered shell talking to FastAPI through `rewrites` (`/api/*` → `API_INTERNAL_URL`, baked at build). shadcn/ui uses **Base UI** (not Radix): triggers take a `render` prop, not `asChild`. `cn` comes from shadcn's `cn` package (via `@/lib/utils`).
- UI: `components/shell/*` (sidebar, mobile Sheet, user menu with theme switch), `components/empty-state.tsx`, `hooks/use-me.tsx`, `lib/api.ts` (fetch wrapper → plain-language `ApiError`). Ctrl/Cmd+K = new chat.
- Tests: backend pytest (`asyncio_mode=auto`), SQLite in-memory via `db.session.set_engine`, `FakeRedis`. Mock Anthropic in all tests.

## Defaults chosen
- New folder `la-agent-hq/` (not replacing la-agent-office); Docker Desktop for local Postgres/Redis; phase-by-phase pace (founder's answers, 2026-10-12).
- Host ports: web **3000**, api **8100** (8000 is used by la-agent-office), Postgres 5432 and Redis 6379 bound to 127.0.0.1.
- Dev machine has Python 3.11; code targets ≥3.11, images use 3.12. Node 24.
- Single `Company` row created on first start (name from `COMPANY_NAME`, default mission from spec).
- Users get `active` flag (deactivate instead of delete).

## Phase status
- [x] **Phase 0 — Foundation**: monorepo, compose (postgres+pgvector, redis, api, worker, web), Alembic 0001, auth + users script, app shell (sidebar, dark mode, mobile drawer, empty states), `/health`. 14 backend tests; frontend lint + typecheck + production build pass.
- [ ] Phase 1 — Chat with the Chief
- [ ] Phase 2 — Agents, Org chart, Hiring
- [ ] Phase 3 — Goals, Tasks, Delegation
- [ ] Phase 4 — Runtime: heartbeats, tools, approvals, live activity
- [ ] Phase 5 — Memory & Knowledge
- [ ] Phase 6 — Business tools
- [ ] Phase 7 — Claude Code bridge
- [ ] Phase 8 — Deploy & harden

## Known issues / not yet verified
- `docker compose up` not yet run on this machine (Docker Desktop being installed). Verified instead: migrations up/down/up + `alembic check` on SQLite, live login flow through the Next.js proxy, production build.
- Playwright UI smoke test is planned for Phase 1 (with the chat screen).
- Login rate limit is per-process memory; move to Redis when the API runs multiple workers.
