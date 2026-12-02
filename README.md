# LA Agent HQ

A private AI office for **Lets Automation** (Surat). You chat with the **Chief** agent, ChatGPT-style. The Chief
hires other agents, gives them tasks, checks their work and reports back, and the agents keep working on a
schedule, 24/7. Anything that leaves the company (WhatsApp, email, posts, code pushes, spending money) waits for
your approval first.

**New here, or no Claude subscription?** Follow [docs/run-without-claude-subscription.md](docs/run-without-claude-subscription.md):
every step and command from installing Docker to your first chat.

## What it does

- **Today (home page):** what needs you, who is working now, what runs later today, what was delivered, and your team at a glance.
- **Chat** with the Chief or any agent. Upload PDF, Word, Excel, CSV, text or images (up to 20 MB).
- **Hiring:** the Chief proposes new agents; you approve, edit or reject (up to 15 agents, 3 levels).
- **Tasks and delegation:** a tasks board, deliverables (documents, slides, reports) and reviews.
- **Approvals:** every outside action waits here. Read-only work (search, reading pages) runs freely.
- **Schedules:** heartbeats, duties, routines and watchers. A heartbeat makes no AI call when there is nothing to do.
- **Knowledge and memory:** company documents with search in any language, notes, and lessons agents learn.
- **Leads and outreach:** public business info only. WhatsApp and email drafts go through Approvals.
- **Chat channels:** talk to the Chief from WhatsApp, Telegram, Slack or Discord.
- **Connected apps:** Gmail, Calendar, Drive, Docs and Sheets ("Sign in with Google"), plus skills and quality checks.
- **Budget:** cost per agent, per person and per model, with a hard monthly limit.
- **Companies and missions:** run client companies (each on its own API key) and multi-step missions.
- **Kill switch:** pause one agent or the whole company.

## AI engine: pick one

| Engine | You need | Cost |
|---|---|---|
| **Claude API key** | an Anthropic API key with credits (console.anthropic.com) | pay per use, shown on the Budget page |
| **Claude plan** | a Claude Pro/Max subscription | included in the plan, within its usage limits |
| **ChatGPT plan** | a ChatGPT plan that includes Codex | included in the plan, within its usage limits (no web search) |

`LLM_BACKEND` in `.env` sets the default. The choice in **Settings → AI engine** wins.
Details: [docs/subscription-login.md](docs/subscription-login.md).

## Quick start (Docker)

You need Docker Desktop and Git. Commands are for PowerShell.

```powershell
git clone https://github.com/lets-automation/LA-Agent-HQ.git la-agent-hq
cd la-agent-hq
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env    # set SESSION_SECRET, POSTGRES_PASSWORD (+ the same in DATABASE_URL), LLM_BACKEND, ANTHROPIC_API_KEY
docker compose up -d --build
docker compose exec api python /app/scripts/create_user.py add --name "Founder" --email you@example.com --role admin
```

Open **http://localhost:3000** and log in. The API runs on http://localhost:8100 (health: `/api/health`;
API docs at `/api/docs` in development only).

## Everyday commands

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Stop (keeps data) | `docker compose stop` |
| Status | `docker compose ps` |
| Logs | `docker compose logs -f --tail 100 api worker` |
| After editing `.env` | `docker compose up -d --force-recreate api worker` |
| Get the newest code and apply it | `git pull` then `docker compose up -d --build` |
| Add a staff login (max 4 users) | `docker compose exec api python /app/scripts/create_user.py add --name "Name" --email name@example.com --role staff` |
| Reset a password | `docker compose exec api python /app/scripts/create_user.py reset --email name@example.com` |
| Turn off a login | `docker compose exec api python /app/scripts/create_user.py deactivate --email name@example.com` |
| Load the `knowledge/` folder | `docker compose exec api python /app/scripts/ingest_knowledge.py` |

Never run `docker compose down -v`: it deletes the database and all files.

## Run without Docker (development)

Needs Python 3.11+ and Node.js 24. Postgres and Redis can still come from Docker.

```powershell
docker compose up -d postgres redis
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt -c requirements.lock
.venv\Scripts\alembic upgrade head
.venv\Scripts\uvicorn app.main:app --port 8100 --reload
```

The backend reads `../.env`. With `RUN_MODE=inline` (the default in `.env.example`) agents run inside the API.
With `RUN_MODE=worker`, also run `.venv\Scripts\arq app.worker.WorkerSettings` from `backend/` in another window.
Then, in a new window:

```powershell
cd frontend
npm install
npm run dev     # http://localhost:3000, forwards /api to port 8100
```

Stop the Docker `api` and `web` services first (`docker compose stop api web worker`): they use the same ports.

## Tests

| Part | Command (from the folder shown) |
|---|---|
| Backend lint (`backend/`) | `.venv\Scripts\ruff check app tests` |
| Backend tests (`backend/`) | `.venv\Scripts\python -m pytest -q` (SQLite, fake Redis, fake Claude: no network) |
| Database migrations (`backend/`) | `.venv\Scripts\alembic check` after a model change |
| Frontend lint and types (`frontend/`) | `npm run lint` and `npx tsc --noEmit` |
| Browser tests (`frontend/`) | `npm run e2e` (Playwright on ports 8101/3001 with a fake Claude; fails on any browser console error) |

## Put it on a server

[docs/DEPLOY.md](docs/DEPLOY.md): a fresh Ubuntu VPS with HTTPS (Caddy), nightly backups, and update, rollback and
restore scripts.

## Project layout

```
backend/            FastAPI app, Python 3.11+
  app/api/          HTTP endpoints (one file per area)
  app/llm/          the one gateway to Claude: logs cost, enforces budgets
  app/runtime/      agent loop, runs, heartbeats, scheduler, recovery
  app/services/     business rules (agents, approvals, leads, engines, channels, ...)
  app/tools/        what agents can do (tasks, leads, outreach, files, ...)
  app/models/       database tables (SQLAlchemy); migrations in alembic/
  app/rag/          knowledge search (embeddings)
  tests/            pytest suite and the fake Claude used by tests
frontend/           Next.js 16 web app (src/app pages, src/components, src/hooks, src/lib)
config/             pricing.yaml (model prices), company_template.yaml (starter agents)
scripts/            create_user, ingest_knowledge, backup, restore, update, rollback
knowledge/          documents to load into the knowledge base
docs/               all guides (see below)
```

## Rules that never change

- Passwords and keys live only in `.env` (git-ignored). Never commit it; `.env.example` is the template.
- Client companies only ever use their **own** API key. Subscriptions and our key are for Lets Automation only.
- New hires and every outside action need the Board's approval. Read-only tools run freely.
- Every AI call goes through one gateway that logs the cost and stops at the company or agent budget.
- Lead research uses public business information only: no personal data, no login or captcha bypass.
- Internal users only (admin + 3 staff). There is no public sign-up.

## Documentation

| File | What's in it |
|---|---|
| [docs/run-without-claude-subscription.md](docs/run-without-claude-subscription.md) | Start-to-end setup with an API key, a ChatGPT plan or the demo |
| [docs/subscription-login.md](docs/subscription-login.md) | The three AI engines, plan usage, sign-in |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Server setup, HTTPS, backups, update and rollback |
| [docs/companies.md](docs/companies.md) | Client companies and templates |
| [docs/missions.md](docs/missions.md) | Multi-step missions |
| [docs/whatsapp-and-telegram.md](docs/whatsapp-and-telegram.md) | WhatsApp, Telegram and other chat channels |
| [docs/apps-skills-quality.md](docs/apps-skills-quality.md) | Connected apps, Google sign-in, skills, quality checks |
| [docs/claude-code-bridge.md](docs/claude-code-bridge.md) | Sending coding work to Claude Code |
| [docs/BUILD_PROMPT.md](docs/BUILD_PROMPT.md) | The original product spec |
| [docs/LAUNCH_AUDIT.md](docs/LAUNCH_AUDIT.md), [docs/SKILL.md](docs/SKILL.md) | Pre-launch audit report and the audit checklist |
| [docs/agents/](docs/agents/) | Notes for coding agents: architecture map, history, testing, learnings |
| [CLAUDE.md](CLAUDE.md), [AGENTS.md](AGENTS.md) | Rules for AI coding assistants (they must stay in this folder) |
