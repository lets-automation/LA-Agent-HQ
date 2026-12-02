# Phase 0 — Project map (generated 2026-12-01)

## Stack
- Backend: Python 3.12 (dev 3.11), FastAPI, SQLAlchemy 2 async, Alembic (0001–0019), arq worker + per-minute scheduler, Redis, Postgres 16 + pgvector (SQLite in tests).
- Frontend: Next.js 16 App Router (client-rendered shell), React 19, SWR, shadcn/ui on Base UI, Tailwind, Playwright e2e.
- AI: Anthropic SDK (api engine) or the founder's Claude / ChatGPT subscriptions via the official CLIs (claude -p / codex exec); local ONNX embeddings (multilingual-e5-small); faster-whisper voice.
- Deploy: docker-compose.yml (postgres, redis, api, worker, web) + docker-compose.prod.yml (Caddy HTTPS, nightly backups).

## Entry points
- `backend/app/main.py` (FastAPI app; lifespan starts scheduler/telegram/channels/redis relay), `backend/app/worker.py` (arq), `frontend/src/app/layout.tsx`, `scripts/` (create_user, backup/restore/update/rollback, ingest_knowledge, check_agent_docs).

## API endpoints (157 operations on 119 paths)
- **activity** (1): GET /api/activity/stream
- **agents** (11): GET /api/agents, GET /api/agents/{agent_id}, GET /api/agents/{agent_id}/inbox, GET /api/agents/{agent_id}/revisions, GET /api/agents/{agent_id}/work, GET /api/models, GET /api/tools, PATCH /api/agents/{agent_id}, POST /api/agents, POST /api/agents/{agent_id}/revisions/{version}/restore, POST /api/agents/{agent_id}/run
- **alerts** (3): GET /api/alerts, POST /api/alerts/dismiss, POST /api/alerts/read
- **approvals** (5): GET /api/approvals, GET /api/approvals/summary, GET /api/approvals/{approval_id}, POST /api/approvals/{approval_id}/approve, POST /api/approvals/{approval_id}/reject
- **attention** (2): GET /api/attention, POST /api/runs/{run_id}/retry
- **auth** (3): GET /api/auth/me, POST /api/auth/login, POST /api/auth/logout
- **budget** (2): GET /api/budget, GET /api/budget/analytics
- **channels** (3): DELETE /api/channels/{channel}/link, GET /api/channels, POST /api/channels/{channel}/link
- **chat** (12): DELETE /api/conversations/{conversation_id}, DELETE /api/projects/{project_id}, GET /api/conversations, GET /api/conversations/{conversation_id}, GET /api/projects, GET /api/projects/{project_id}, PATCH /api/conversations/{conversation_id}, PATCH /api/projects/{project_id}, POST /api/conversations, POST /api/conversations/{conversation_id}/messages, POST /api/conversations/{conversation_id}/regenerate, POST /api/projects
- **companies** (6): GET /api/companies, GET /api/companies/{company_id}/export, PATCH /api/companies/{company_id}, POST /api/companies, POST /api/companies/switch, POST /api/companies/{company_id}/delete
- **company** (3): GET /api/company, GET /api/company/system, PATCH /api/company
- **engines** (11): GET /api/engines, GET /api/engines/guard, GET /api/engines/{engine}/login, POST /api/engines/claude-cli/limits/refresh, POST /api/engines/claude-cli/login/code, POST /api/engines/{engine}/login, POST /api/engines/{engine}/login/cancel, POST /api/engines/{engine}/logout, PUT /api/engines/active, PUT /api/engines/guard, PUT /api/engines/models
- **files** (2): GET /api/files/{file_id}, POST /api/files
- **health** (3): GET /api/health, GET /api/health/details, GET /health
- **hiring** (4): GET /api/hires, GET /api/hires/{hire_id}, POST /api/hires/{hire_id}/approve, POST /api/hires/{hire_id}/reject
- **integrations** (3): GET /api/integrations/whatsapp/meta, POST /api/integrations/whatsapp/inbound, POST /api/integrations/whatsapp/meta
- **knowledge** (10): DELETE /api/knowledge/{doc_id}, DELETE /api/memory/{memory_id}, GET /api/knowledge, GET /api/knowledge/search, GET /api/knowledge/{doc_id}/download, GET /api/memory, PATCH /api/memory/{memory_id}, POST /api/knowledge, POST /api/knowledge/{doc_id}/reindex, POST /api/memory
- **leads** (10): DELETE /api/leads/{lead_id}, GET /api/leads, GET /api/leads/export.csv, GET /api/leads/followups, GET /api/leads/{lead_id}/messages, PATCH /api/leads/{lead_id}, POST /api/leads, POST /api/leads/import, POST /api/leads/{lead_id}/followups/stop, PUT /api/leads/followups
- **mcp** (6): DELETE /api/mcp/{server_id}, GET /api/mcp, PATCH /api/mcp/{server_id}, POST /api/mcp, POST /api/mcp/{server_id}/refresh, PUT /api/mcp/{server_id}/policies
- **missions** (3): GET /api/missions, GET /api/missions/{mission_id}, POST /api/missions/{mission_id}/cancel
- **quality** (9): DELETE /api/checks/{case_id}, DELETE /api/messages/{message_id}/feedback, GET /api/agents/{agent_id}/checks, PATCH /api/checks/{case_id}, POST /api/agents/{agent_id}/checks, POST /api/agents/{agent_id}/checks/run, POST /api/checks/{case_id}/run, POST /api/messages/{message_id}/save-check, PUT /api/messages/{message_id}/feedback
- **research** (2): GET /api/research, GET /api/research/{job_id}
- **routines** (7): DELETE /api/routines/{routine_id}, GET /api/routines, GET /api/routines/{routine_id}/runs, PATCH /api/routines/{routine_id}, POST /api/routines, POST /api/routines/hooks/{token}, POST /api/routines/{routine_id}/run
- **skills** (8): GET /api/skills, GET /api/skills/{skill_id}, GET /api/skills/{skill_id}/versions/{version}, PATCH /api/skills/{skill_id}, POST /api/skills, POST /api/skills/{skill_id}/test, POST /api/skills/{skill_id}/versions/{version}/restore, PUT /api/skills/{skill_id}/agents
- **telegram** (4): DELETE /api/telegram/link, GET /api/telegram, POST /api/telegram/link, POST /api/telegram/test
- **users** (3): GET /api/users, PATCH /api/users/{user_id}, POST /api/users
- **watchers** (5): DELETE /api/watchers/{watcher_id}, GET /api/watchers, PATCH /api/watchers/{watcher_id}, POST /api/watchers, POST /api/watchers/{watcher_id}/check
- **work** (16): DELETE /api/goals/{goal_id}, DELETE /api/tasks/{task_id}, GET /api/deliverables, GET /api/deliverables/{deliverable_id}, GET /api/deliverables/{deliverable_id}/download, GET /api/goals, GET /api/runs, GET /api/runs/{run_id}, GET /api/runs/{run_id}/timeline, GET /api/tasks, GET /api/tasks/{task_id}, PATCH /api/goals/{goal_id}, PATCH /api/tasks/{task_id}, POST /api/goals, POST /api/tasks, POST /api/tasks/{task_id}/comments

## Pages (19)
- /, /activity, /agents, /agents/[id], /approvals, /budget, /c/[id], /deliverables/[id], /knowledge, /leads, /login, /org, /projects/[id], /routines, /settings, /skills, /tasks, /tasks/[id], /watchers

## Database tables (36)
- agent, agent_revision, alert, approval, channel_link, chat_project, company, conversation, deliverable, eval_case, eval_run, feedback, goal, hire_request, inbox_item, knowledge_chunk, knowledge_doc, lead, lead_message, llm_usage, mcp_server, memory, message, mission, research_job, routine, run, skill, skill_version, task, task_comment, telegram_link, uploaded_file, user, user_session, watcher

## External services
- Anthropic API (optional; `ANTHROPIC_API_KEY`, per-client-company keys) · Claude Code CLI + Codex CLI (subscription login on the `cli` volume) · Anthropic web_search/web_fetch
- WhatsApp (Meta Cloud API or generic webhook; inbound webhooks) · SMTP email · Telegram bot (long polling) · Slack Socket Mode · Discord gateway
- LinkedIn posting webhook (Zapier/Make) · Claude Code routine trigger (`ROUTINE_FIRE_URL`) · MCP servers (user-configured) · Watchers fetch public pages/RSS
- OpenTelemetry OTLP collector (optional) · Hugging Face model downloads (embeddings, whisper) on first use

## User-facing features (Phase 2 checklist)
See LAUNCH_AUDIT.md § Feature completeness.
