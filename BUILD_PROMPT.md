# BUILD PROMPT — "LA Agent HQ"
### A ChatGPT-style chat + Paperclip-style AI company: one Chief Agent that hires, manages and runs other agents 24/7

You are building **LA Agent HQ** for **Lets Automation** (AI/ML & automation company, Surat, Gujarat; founder + 3 staff).
The founder chats with ONE main agent — the **Chief** — exactly like ChatGPT/Grok. The Chief turns goals into tasks, **hires specialist agents** (research, lead gen, sales writing, content, tech, ops…) when needed, delegates, monitors, and reports back. Agents keep working on a heartbeat schedule even when nobody is online.

Work in **phases**. Finish ONE phase, run tests, give me a short summary + exact run commands, then STOP and wait for `next phase`.

---

## 0. HARD RULES (never break)

1. **Claude access = API key only.** All model calls use `ANTHROPIC_API_KEY` from `.env` via the official `anthropic` SDK. NEVER read, copy or use Claude.ai / Claude Code OAuth tokens or `~/.claude` credentials in app code.
2. **Secrets** live in `.env` (git-ignored from the first commit). Ship `.env.example` only. Never log secrets.
3. **One LLM gateway** (`backend/app/llm/gateway.py`). Every call logs tokens + cost per agent/task and is **refused** when the agent budget, or the company `MONTHLY_BUDGET_USD` (default 90), is used up. Prices live in `config/pricing.yaml` (TODO: verify on docs.claude.com).
4. **Models from env:** `MODEL_CHIEF=claude-opus-5-5`, `MODEL_WORKER=claude-sonnet-5-5`, `MODEL_CHEAP=claude-haiku-5-5`. Each agent stores its own model choice.
5. **Board control (the human is the Board):**
   - Hiring a new agent → needs my approval (setting: `AUTO_APPROVE_HIRES=false`).
   - Any **external action** (send WhatsApp/email, post on social media, push code, spend money, call an external API that writes data) → goes to the **Approvals** queue. Read-only actions (search, fetch, read knowledge) run freely.
   - Kill switch: pause one agent or the whole company instantly.
6. **Cost-safe heartbeats:** a heartbeat makes NO LLM call unless the agent has new inbox items, assigned tasks, or a scheduled duty due. Idle = free.
7. **Limits:** max 15 agents, max 25 tool steps per run, max 3 levels of hierarchy, max run time 10 min — all configurable.
8. **Lead research ethics:** public business info only (company, website, public business phone/email, industry, city). No personal-data scraping, no login/captcha bypass, respect robots.txt.
9. Internal users only (founder = admin + 3 staff). No public sign-up.

---

## 1. PRODUCT — what I should see

**Left sidebar (like ChatGPT):** `+ New chat` · chat history · `Agents` · `Org chart` · `Tasks` · `Approvals (badge)` · `Activity` · `Knowledge` · `Budget` · `Settings`.

**Chat (main screen)**
- Chat with the **Chief** by default; a dropdown lets me chat directly with any agent.
- Streaming Markdown answers, code blocks, tables, file upload (pdf/docx/xlsx/images), copy/regenerate, dark mode, mobile-friendly.
- Inline **cards** inside chat when the Chief acts: `Hire proposal` (Approve / Edit / Reject), `Task created`, `Agent working…` (live), `Deliverable ready` (open/download), `Approval needed`.
- Shows tool activity as collapsible steps ("Searched web: …", "Assigned task to Research Analyst"). Do NOT expose raw hidden reasoning; show actions and short status lines.

**Agents page / Agent profile**
- Card per agent: avatar, name, title, manager, model, status (idle/working/paused), heartbeat schedule, budget used/limit, tools allowed, last run.
- Profile tabs: Overview · Instructions (editable system prompt) · Tools · Memory · Tasks · Runs (full log) · Chat.

**Org chart:** tree view: Board (me) → Chief → managers → specialists. Drag to change manager.

**Tasks:** Kanban (Backlog / Todo / In progress / Review / Done / Blocked) + list view. Each task shows its **goal chain** (Company mission → Goal → Project → Task), assignee, comments thread (agents + humans), deliverables, cost.

**Approvals:** queue of hire proposals + external actions with full preview; approve / edit / reject with comment.

**Activity:** live feed (SSE) of all agent runs and events; filter by agent.

**Budget:** month spend vs limit, per agent, per task, per model; chart by day.

**Knowledge:** upload company docs (services, pricing, case studies, proposals, SOPs) → indexed for RAG; shared "Company Memory" notes editable by me.

---

## 2. CORE CONCEPTS (data model)

- `Company(id, name, mission, monthly_budget_usd, settings_json)`
- `User(id, name, email, role[admin|staff], password_hash)`
- `Agent(id, name, title, role_description, system_prompt, model, manager_agent_id NULL=reports to Board, tools[] , skills[], heartbeat_cron NULL, monthly_budget_usd, status[active|paused|terminated], created_by[human|agent_id], created_at)`
- `HireRequest(id, proposed_by_agent_id, spec_json, reason, status[pending|approved|rejected], decided_by, decided_at)`
- `Goal(id, parent_goal_id, title, description, owner_agent_id, status)` — mission → goals → projects (projects are goals with `kind=project`)
- `Task(id, goal_id, title, description, assignee_agent_id, created_by, status, priority, due_at, result_summary)`
- `TaskComment(id, task_id, author_type[agent|user], author_id, body, created_at)`
- `Deliverable(id, task_id, kind[markdown|file|link|dataset], title, content_or_path)`
- `InboxItem(id, agent_id, kind[task_assigned|comment|message|approval_result|schedule], ref_id, read)`
- `Run(id, agent_id, trigger[chat|heartbeat|task|manual], status, started_at, finished_at, steps_json, cost_usd, error)`
- `Approval(id, agent_id, action_type, payload_json, preview, status, decided_by)`
- `Memory(id, scope[company|agent], agent_id NULL, key, content, updated_at)`
- `Conversation / Message` for chats (with `agent_id`).
- `LLMUsage(id, ts, agent_id, task_id, model, input_tokens, output_tokens, cost_usd)`

---

## 3. AGENT RUNTIME (the heart)

**Agent loop** (`backend/app/runtime/agent_loop.py`) — own harness on the Messages API with tool use:
1. Build context: agent system prompt + company mission + goal chain of current task + agent memory + relevant company memory/RAG + inbox items. Use prompt caching on the stable prefix.
2. Call model with the agent's allowed tools → execute tool calls → feed results back → repeat until done or limits hit.
3. Persist every step to `Run.steps_json`, stream events to the UI via SSE (Redis pub/sub).
4. On finish: post task comment/result, update task status, write memory notes the agent chose to save, notify manager's inbox.

**Heartbeats** (`backend/app/runtime/scheduler.py`): APScheduler (or arq cron) in a separate `worker` container. Every minute: for each active agent whose `heartbeat_cron` is due → if inbox/tasks/duty non-empty → enqueue a run; else skip (no cost). Also enqueue runs immediately when a task is assigned or a message arrives.

**Tool registry** (`backend/app/tools/`) — each tool = name, JSON schema, `side_effect: read|write|external`, handler. `external` tools create an `Approval` instead of executing until approved.

| Tool | Who gets it by default | Type |
|---|---|---|
| `web_search`, `web_fetch` (Anthropic server tools; verify current tool versions in docs) | Research, Lead, Sales, Content, Chief | read |
| `knowledge_search` (RAG) | all | read |
| `memory_read`, `memory_write` | all | write (internal) |
| `task_create`, `task_assign`, `task_update`, `task_comment`, `task_list` | Chief + managers (create/assign); all (update/comment) | write (internal) |
| `hire_agent(spec)` → creates HireRequest | Chief (+ managers if allowed) | write (needs approval) |
| `pause_agent`, `update_agent_instructions` | Chief | write (internal, logged) |
| `ask_board(question)` → posts a question card in my chat | all | write (internal) |
| `save_deliverable(markdown/file)` (docx/xlsx/pdf export) | all | write (internal) |
| `leads_upsert`, `leads_query` | Lead Hunter, Sales | write (internal) |
| `send_whatsapp`, `send_email`, `post_linkedin` | Sales, Content | **external → approval** |
| `http_request` (domain allowlist from settings) | none by default | external → approval |
| `delegate_to_claude_code` (Phase 7) | Tech Lead | external → approval |

**Hiring flow:** Chief decides a skill gap → calls `hire_agent` with `{name, title, role_description, system_prompt, model, tools, heartbeat_cron, monthly_budget_usd, manager}` + reason → card appears in my chat + Approvals → on approve the agent is created, gets an onboarding inbox item, and starts. The Chief must write specific, testable instructions (role, inputs, outputs, quality bar, when to escalate).

**Starter company (seed template — created on first run, all editable):**

| Agent | Model | Heartbeat (IST) | Job |
|---|---|---|---|
| **Chief** (CEO) | CHIEF | every 2h, 09:00–21:00 | Owns mission, plans weekly goals, hires, delegates, reviews, daily brief to Board at 21:00 |
| **Research Analyst** | WORKER | on task | Deep web research, competitor/market/tech reports with sources |
| **Lead Hunter** | WORKER | daily 07:00 | Finds 15–25 ICP-fit businesses (Surat/Gujarat: textile, diamond, jewellery, packaging, hospitals/clinics, manufacturers), scores fit, saves leads |
| **Sales Writer** | WORKER | daily 09:30 | Follow-up drafts (English/Gujarati/Hindi), proposals from knowledge base → approvals |
| **Content Marketer** | WORKER | Mon/Wed/Fri 10:00 | LinkedIn/Instagram posts & carousel scripts about our AI work → approvals |
| **Tech Lead** | WORKER | on task | Specs, architecture notes, estimates; later delegates coding to Claude Code |
| **Ops Reporter** | CHEAP | daily 20:30 | Collects all runs/costs/results → summary for Chief |

Company mission default (editable): *"Grow Lets Automation's revenue by winning more AI automation projects from Gujarat businesses, while delivering client work faster."*

---

## 4. TECH STACK

- **Frontend:** Next.js (App Router) + TypeScript + Tailwind + shadcn/ui + lucide icons; `react-markdown` + syntax highlight; React Flow for org chart; dnd-kit for Kanban; SSE for streaming. Clean, premium, ChatGPT-like look; dark/light; fully responsive.
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, `anthropic` SDK.
- **DB/Queue:** PostgreSQL 16 (+ `pgvector` for RAG), Redis (queue + pub/sub). Worker with `arq`.
- **Embeddings:** local `intfloat/multilingual-e5-small` (English/Hindi/Gujarati), stored in pgvector.
- **Files:** local volume `/data/files`; exports via `python-docx`, `openpyxl`, `weasyprint`.
- **Auth:** email + password (bcrypt), httpOnly session cookie, roles.
- **Infra:** Docker Compose: `web`, `api`, `worker`, `postgres`, `redis`, `caddy` (auto HTTPS).
- **Tests:** pytest (mock Anthropic client — no real API calls in tests), Playwright smoke test for UI.

**Repo layout**
```
la-agent-hq/
├── CLAUDE.md            # rules + phase status for future Claude Code sessions
├── BUILD_PROMPT.md
├── .env.example  docker-compose.yml  Caddyfile
├── config/ pricing.yaml  company_template.yaml  tools.yaml
├── backend/app/ main.py  db/  models/  api/  llm/  runtime/  tools/  rag/  services/
├── backend/tests/
├── frontend/ (Next.js)
├── knowledge/           # company docs to ingest
└── scripts/ create_user.py  seed_company.py  ingest_knowledge.py  backup.sh
```

---

## 5. PHASES

### Phase 0 — Foundation
Monorepo, Docker Compose (postgres, redis, api, worker, web), Alembic migrations, auth + users script, app shell with sidebar + dark mode, `/health`, `CLAUDE.md`.
**Done when:** `docker compose up` → I log in and see the empty shell; tests pass.

### Phase 1 — Chat with the Chief (our ChatGPT)
LLM gateway with budget guard + usage logging; conversations; streaming chat UI with Markdown, file upload (text extracted and added to context), regenerate, rename/delete chats; Budget page (basic).
**Done when:** I chat with the Chief, upload a PDF and ask about it, and see the cost on the Budget page.

### Phase 2 — Agents, Org chart, Hiring
Agent model + CRUD, seed starter company from `config/company_template.yaml`, Agents page + profile, Org chart, `hire_agent` tool + HireRequest + approval cards in chat, chat directly with any agent.
**Done when:** I tell the Chief "we need someone to track competitor AI agencies in Gujarat" → it proposes a hire → I approve → the new agent shows in the org chart.

### Phase 3 — Goals, Tasks, Delegation
Goal tree + tasks + comments + deliverables; Kanban; task tools; Chief breaks my request into tasks and assigns them; agents run on assignment; results come back to the Chief, who reports to me in chat.
**Done when:** "Research the top 10 diamond companies in Surat and draft outreach for 3" → tasks are created, assigned, executed, and the deliverables are linked in chat.

### Phase 4 — Runtime: heartbeats, tools, approvals, live activity
Scheduler/worker, inbox system, full tool registry with read/write/external types, Approvals queue, Activity feed (SSE), pause/kill switch, per-agent budgets enforced, run logs with each step.
**Done when:** agents wake on schedule (skip when idle), external actions wait in Approvals, and I can watch runs live.

### Phase 5 — Memory & Knowledge
RAG ingest (pdf/docx/md/xlsx) to pgvector, `knowledge_search`, company + agent memory with UI, automatic "lessons learned" note after each completed task (short).
**Done when:** agents cite our own pricing/case studies in proposals, and memory notes appear and are editable.

### Phase 6 — Business tools
Leads module (table + import/export + dedupe) and lead tools; docx proposal export with Lets Automation branding; WhatsApp sending via my existing WhatsApp agent/API (configurable webhook URL; approval required); email via SMTP (approval required); daily 21:00 Board brief in chat.
**Done when:** Lead Hunter fills leads every morning, Sales Writer's drafts wait in Approvals, and the daily brief arrives.

### Phase 7 — Claude Code bridge (optional, for coding work)
`delegate_to_claude_code(task)` tool for Tech Lead: after approval, POSTs the task text to a Claude Code **Routine API trigger** URL that I created on my own claude.ai account (`ROUTINE_FIRE_URL`, `ROUTINE_FIRE_TOKEN` in `.env`); stores the returned session URL on the task. Write `docs/claude-code-bridge.md` with click-by-click setup at claude.ai/code/routines.
**Done when:** an approved coding task opens a Claude Code cloud session and its link shows on the task.

### Phase 8 — Deploy & harden
Caddy HTTPS on `hq.<domain>`, nightly Postgres backup (14 days), log rotation, rate limits, health dashboard, `DEPLOY.md` (fresh Ubuntu VPS → running in < 30 min), update/rollback commands.
**Done when:** I can follow DEPLOY.md on a fresh VPS.

### Phase 9 (later) — Templates & multi-workspace
Export/import a company template (agents + tools + prompts). Multiple workspaces with isolated data. **Each workspace must use its own Anthropic API key** (if this is ever offered to clients, they bring their own key — never route clients through our key or any Claude subscription).

---

## 6. QUALITY BAR
- Type hints, small modules, docstrings on public functions; no dead code.
- Tests: budget refusal, hire approval flow, external-action approval gate, heartbeat skip-when-idle, task delegation chain, auth/roles. Mock Anthropic in tests.
- UI must feel like a polished product (ChatGPT/Grok level): smooth streaming, empty states, loading skeletons, toasts, keyboard shortcuts (Cmd/Ctrl+K new chat).
- Plain-language error messages.
- After each phase: update `CLAUDE.md` → "Phase status" + known issues, then commit.

## 7. START
Begin with **Phase 0**. Ask at most 3 truly blocking questions; otherwise choose sensible defaults and record them in `CLAUDE.md`.
