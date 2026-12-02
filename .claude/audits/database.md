# Database audit: LA Agent HQ (pre-launch)

Auditor: database. Date: 2026-12-01. Scope: `backend/app/models`, `backend/alembic` (0001..0019), `backend/app/db`,
query patterns in `api/`, `services/`, `runtime/`, `tools/`, `rag/`, compose files, backup/restore/update/rollback scripts.

Method: read-only. Model/migration drift was checked by replaying every migration onto an **ephemeral in-memory SQLite**
database (bypassing `alembic/env.py`, so no real DB URL was touched) and running `alembic.autogenerate.compare_metadata`
against `Base.metadata`, then downgrading the same in-memory DB to `base`. No project database, Docker service or test
suite was run.

Status: COMPLETE.

## Summary

- **Migrations are in sync with the models**: 0 differences after replaying 0001..0019 (37 tables incl. `alembic_version`).
  A full downgrade to `base` succeeds on an empty DB.
- **Every foreign key has an explicit `ondelete`**, and the rules created by the migrations match the models for every FK
  (reflected from the replayed schema: 0 mismatches). All 24 tables with `company_id` have an index on it and
  `ON DELETE CASCADE` to `company`; the 12 tables without it are global (`company`, `user`, `user_session`) or children
  that cascade from a scoped parent (`message`, `task_comment`, `knowledge_chunk`, `agent_revision`, `skill_version`,
  `eval_run`, `lead_message`) or per-user links (`telegram_link`, `channel_link`).
- **Every NOT NULL column added to an existing table has a `server_default`** (0008 `links`, 0010 `followup_step`,
  0013 `depends_on`, 0014 `review_gate`/`reviews`/`attempt`/`company_wide`, 0015 `heartbeat_checklist`, 0016 `meta`,
  0017 `duration_ms`, 0019 `pinned`/`archived`). 0012 adds `company_id` nullable, backfills, then sets NOT NULL.
- Per-company unique constraints exist where the code relies on them (agent name, lead website/phone keys, MCP slug,
  skill name, alert key).
- Seed / first-run code is non-destructive (creates the company and starter agents only when none exist).
- Main risks: **an approval can be executed twice** (no row lock or atomic claim), **chats lock up for good and runs stay
  "running" after any restart mid-answer** (nothing resets them), the **restore script is not safe for its documented
  use**, SSE requests pin a pooled connection idle-in-transaction, and several pages load whole histories into Python.

| Severity | Count |
|---|---|
| BLOCKER | 0 |
| HIGH | 3 |
| MEDIUM | 9 |
| LOW | 12 |

---

## HIGH

### H1. Approving the same action twice runs it twice (no row lock / atomic claim)
- **Where:** `services/approvals.py:41-74` checks `approval.status != pending` on a plain-loaded row (line 43), then
  calls the tool handler (line 62: the WhatsApp/email send, LinkedIn post, Claude Code routine fire, MCP write call) and
  only sets `status` in memory; the commit happens later in the caller (`api/approvals.py:66-73` →
  `commit_and_wake`). Approvals can be decided from the web UI, Telegram buttons and Slack/Discord/WhatsApp
  (`approve 12`). There is no `with_for_update()`, conditional `UPDATE`, or advisory lock anywhere in the backend
  (grep for `with_for_update|FOR UPDATE|advisory`: no matches).
- **Why:** a double-click, two admins, or web + Telegram at the same moment both read `pending`, both run the handler,
  and both commit `executed`: the lead gets the message twice, a post goes out twice, a routine fires twice. That breaks
  "one approval = one fire" (CLAUDE.md, Claude Code bridge) and the Board-control rule for external actions. A DB error
  on the final commit also leaves an already-sent action `pending`, so it can be approved and sent again. The handler
  also runs inside the request's open transaction (SMTP/HTTP calls while holding a DB connection).
- **Fix:** claim the row atomically before performing the action, in its own short transaction:
  `UPDATE approval SET status='executing', decided_by=:u, decided_at=now() WHERE id=:id AND status='pending'`
  (check `rowcount == 1`, else "already decided"), commit, run the handler, then write `executed|failed` + result in a
  second transaction. Add `executing` to `ApprovalStatus` (VARCHAR column, no migration needed for the value) and show
  stale `executing` rows in Needs attention. Apply the same claim pattern to hire approvals (`services/hiring.py:38-48`, same unlocked status check), where
  a concurrent double approve ends in an `IntegrityError` on `uq_agent_company_name` (500) instead of a clear message.

### H2. Restarts leave chats permanently "busy" and runs permanently "running"
- **Where:** chat turns run as in-process tasks (`runtime/chat.py:195-220`); the only cleanup of a `streaming` message
  is the `except` block in that task (`chat.py:205-212`). Runs are marked `running` in `runtime/runner.py:156` and
  `runtime/chat.py:116`; the only reset is the `except` in `runtime/queue.py:91-97`. Neither the API lifespan
  (`main.py:73-101`), the worker startup (`worker.py:35-41`) nor the scheduler (`runtime/scheduler.py:85`, which only
  re-dispatches `queued` runs) touches rows left `streaming`/`running` by a process that died.
- **Why:** every deploy (`scripts/update.sh:23` recreates api + worker), crash or OOM during a chat answer leaves the
  assistant message `status='streaming'`. From then on `_busy()` (`api/chats.py:166-168`) returns true for that chat, so
  **send and regenerate return 409 "Still answering…" forever** (`chats.py:178-179`, `chats.py:203-204`), and the same
  check blocks the Telegram and channel bots (`services/telegram.py:295`, `services/channels.py:71`). Interrupted worker
  runs stay `running` forever: the agent shows as "working" (`api/agents.py:72`), the health page counts them
  (`api/health.py:111`), they never get a `retry_at`, and the inbox items they consumed stay read (they are only reset on
  a handled failure, `runner.py:200-201`). Knowledge docs interrupted mid-index stay `processing` the same way.
- **Fix:** add a reaper: on API startup mark `message.status='streaming'` → `error` ("Interrupted by a restart, please
  retry") and `run` rows with `trigger='chat' AND status='running'` → `failed`; in the scheduler tick, mark non-chat
  runs `running` with `started_at < now - (MAX_RUN_MINUTES + margin)` → `failed` with `retry_at` set (so self-healing
  re-queues them and un-reads their inbox items), and docs stuck in `processing` for > N minutes → `failed`.


### H3. `restore.sh` restores into the live schema with `--clean`; breaks when the current schema is newer than the dump (the documented rollback path)
- **Where:** `scripts/restore.sh:21` (`pg_restore -U hq -d hq --clean --if-exists --no-owner < "$DUMP"`);
  `scripts/rollback.sh:4-5` tells the operator to use `restore.sh` with the backup taken by `update.sh` when a downgrade
  can't run, i.e. exactly when the live schema is **newer** than the dump.
- **Why:** `pg_restore --clean` only drops the objects that are *in the archive*. Tables added by newer migrations stay.
  Any of them with a foreign key to a restored table (e.g. a new `chat_project` row referencing `company`/`user`/`agent`,
  every new company-scoped table references `company`) makes `DROP TABLE company` fail ("other objects depend on it").
  pg_restore then continues (no `--exit-on-error`), CREATE/COPY of those tables fail on existing objects/duplicate keys,
  and it exits non-zero. Because the script runs with `set -e`, it aborts **before** `$COMPOSE up -d` (line 25), leaving
  the app stopped on a half-restored database. Even when it gets through, `alembic_version` now says the old revision
  while the newer tables still exist, so the api's `alembic upgrade head` on start (`backend/Dockerfile:39`) tries to
  `create_table` an existing table and the api crash-loops. There is also no `--single-transaction`, so any failure
  leaves partial state. CLAUDE.md already lists the restore script as "not yet verified".
- **Fix:** restore into an empty schema in one transaction:
  ```bash
  $COMPOSE stop web worker api
  $COMPOSE exec -T postgres psql -U hq -d hq -v ON_ERROR_STOP=1 -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
  $COMPOSE exec -T postgres pg_restore -U hq -d hq --no-owner --single-transaction --exit-on-error < "$DUMP"
  ```
  (the dump contains `CREATE EXTENSION vector`; the image ships pgvector). Optionally `pg_restore --list` the file first
  to validate it. Rehearse a restore on a staging VPS before launch, including the "update then restore" case.

---

## MEDIUM

### M1. SSE endpoints hold a pooled DB connection idle-in-transaction for the whole stream
- **Where:** `api/activity.py:23` (`Depends(current_user)` → `get_db`), `api/chats.py:172-194` (`send_message`) and
  `api/chats.py:197-218` (`regenerate`); `api/deps.py:23-29` runs `user_for_token` + `db.get(Company)` /
  `tenancy.primary_id`, which autobegins a transaction on the request session.
- **Why:** with the installed FastAPI, yield dependencies are closed **after** the response has finished streaming
  (`fastapi/routing.py:147-152`: `await response(scope, receive, send)` runs inside the request `AsyncExitStack`). So
  each open Activity page (`frontend/src/app/(app)/activity/page.tsx:55` opens an `EventSource` for as long as the tab is
  open) and each chat answer in progress keeps one pool connection checked out, idle in transaction, holding
  `ACCESS SHARE` locks on `user`, `user_session`, `company` (and `message`/`conversation` for chats). The API process also
  runs chat turns, Telegram/Slack/Discord handlers and (inline mode) the scheduler on the same default pool (M2). A few
  forgotten Activity tabs plus concurrent chats can exhaust the 15 connections; every other request then waits
  `pool_timeout` (30 s) and fails. Long idle-in-transaction sessions also block any DDL needing `ACCESS EXCLUSIVE` on
  those tables.
- **Fix:** don't keep the request session for streaming responses: `await db.commit()` / `await db.close()` before
  returning the `StreamingResponse` (chats), and for `/api/activity/stream` resolve the user with a short-lived session
  (or `Depends(get_db, scope="function")` where available) so the connection is released before streaming. Add a
  Postgres `idle_in_transaction_session_timeout` as a backstop (see M2).

### M2. Connection pool left at defaults; no server-side timeouts
- **Where:** `db/session.py:31` (`create_async_engine(get_settings().database_url, pool_pre_ping=True)`).
- **Why:** defaults are `pool_size=5`, `max_overflow=10`, `pool_timeout=30`, no `pool_recycle`, and no
  `statement_timeout` / `idle_in_transaction_session_timeout`. Two processes (api + worker with `max_jobs = 4`,
  `worker.py:50`) each get up to 15 connections; fine for Postgres' default 100, but the API side is shared by request
  handlers, SSE streams (M1), background chat turns, channel bots and research/mission fan-out, with no visibility when it
  saturates. A runaway query or a stuck transaction has no upper bound.
- **Fix:** make pool settings explicit and configurable (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `pool_timeout=10`,
  `pool_recycle=1800`) and pass asyncpg server settings, e.g.
  `connect_args={"server_settings": {"idle_in_transaction_session_timeout": "60000", "statement_timeout": "30000"}}`
  (Postgres only; skip on SQLite). Surface pool checked-out count on `/api/health/details`.

### M3. Pages and tools load whole months / histories of rows into Python
- **Where / why:**
  - `api/budget.py:45` and `api/budget.py:110`: `select(LLMUsage)` for the whole month as ORM objects, then aggregated
    in Python. `llm_usage` gets one row per model call (every tool step of every run, 24/7), so this grows to tens of
    thousands of rows per month and is reloaded on every Budget page view.
  - `tools/reports.py:45`: `select(Run).where(Run.created_at >= since)` loads a week of full `Run` rows including the
    large `steps_json` column, just to count/summarise (used by the 21:00 brief and the Ops Reporter).
  - `services/work.py:107-110`: loads **all** messages of all the viewer's chats with an agent (no limit), then keeps
    only the last `limit` pairs (`work.py:123`). For the Chief this is every message ever written to it.
  - `api/attention.py:34-35`: all succeeded runs in the lookback window (full rows) to filter ≤50 failures.
  - `services/memory.py:35`: all company memory rows on every run (rendering is size-capped, the query is not).
- **Fix:** aggregate in SQL (`GROUP BY agent_id, model, date_trunc('day', created_at AT TIME ZONE 'Asia/Kolkata')`),
  select only needed columns (`load_only` / column selects, never `steps_json` for counts), add `LIMIT`s and push the
  "last N pairs" logic into the query (`ORDER BY id DESC LIMIT 2*limit`).

### M4. Missing composite indexes on hot filters
- **Where / why:**
  - `run.created_at` has **no index** (`models/work.py:123-143`, migrations 0004/0014). It is filtered on every
    `enqueue_run` (`runtime/queue.py:51-52`, hourly cap: `agent_id = ? AND trigger != 'chat' AND created_at >= now-1h`),
    on the health page (`api/health.py:113-114`), attention (`api/attention.py:31-35`) and reports
    (`tools/reports.py:45`). `run` is one of the fastest-growing tables. Suggested: `(agent_id, created_at)` and
    `(status, created_at)`.
  - `llm_usage`: the budget guard runs `SUM(cost_usd) WHERE company_id = ? AND created_at >= ?` (plus `agent_id`) before
    **every** model call (`llm/gateway.py:105-112`, called from `ensure_allowed`, `gateway.py:115-138`); only
    single-column indexes exist (`ix_llm_usage_created_at`, `ix_llm_usage_company_id`, `ix_llm_usage_agent_id`).
    Suggested: `(company_id, created_at)` and `(agent_id, created_at)`, optionally `INCLUDE (cost_usd)`.
  - `inbox_item (agent_id, read)` (`runtime/runner.py:126`, scheduler heartbeat checks) and
    `task (assignee_agent_id, status)` (runner/scheduler/work pages) are served by separate single-column indexes.
- **Fix:** add these in a new migration (`op.create_index(..., postgresql_concurrently=True)` inside
  `op.get_context().autocommit_block()` on Postgres if the tables are already large).

### M5. N+1 queries in list endpoints
- **Where:**
  - `api/missions.py:22-24` → `services/missions.py:291-292`: per mission, one `select(Task)` for its steps **and** one
    `select(Agent)` of all agents; 50 missions = 101 queries.
  - `api/hires.py:57` → `api/hires.py:32`: `select(Agent)` (all agents) once per hire row; 100 rows = 101 queries.
  - `api/skills.py:67` → `services/skills.py:142`: `select(Agent)` per skill.
  - `api/routines.py:78` → `api/routines.py:51-53`: 3 queries per routine (agent, last task, task count).
  - `api/approvals.py:51` → `api/approvals.py:27`: `db.get(Agent)` per row (identity map caps this at one per agent).
- **Why:** each list call is O(rows) round trips; the missions list is also what the UI reloads.
- **Fix:** load agents once per request and pass the dict in; fetch mission steps with one
  `select(Task).where(Task.mission_id.in_(ids))`; routine stats with one grouped query
  (`SELECT routine_id, count(*), max(id) ... GROUP BY routine_id`).

### M6. pgvector HNSW search filters after the index scan; pgvector version unpinned
- **Where:** `rag/store.py:104-110` (`WHERE d.status='ready' AND d.embedder=:emb AND (... d.company_id=:cid) ORDER BY
  c.embedding <=> :q LIMIT :k`), index `ix_knowledge_chunk_embedding` (`alembic/versions/0006_knowledge.py:71-72`);
  image `pgvector/pgvector:pg16` (`docker-compose.yml:40`, `docker-compose.prod.yml:32`).
- **Why:** an HNSW scan returns at most `hnsw.ef_search` (default 40) candidates, and the `WHERE` filters are applied
  afterwards. Once several companies share the table, or docs indexed by an old embedder remain (`stale`), a company's
  search can return fewer than `k` hits or none even though matching chunks exist. The floating image tag means the
  pgvector version (and whether `hnsw.iterative_scan`, added in 0.8.0, is available) can change on any rebuild.
- **Fix:** pin the image to an exact tag (e.g. `pgvector/pgvector:0.8.x-pg16`), and in `search()` run
  `SET LOCAL hnsw.iterative_scan = relaxed_order` (pgvector ≥ 0.8) or `SET LOCAL hnsw.ef_search = 200` in the same
  transaction. Consider denormalising `company_id`/`embedder` onto `knowledge_chunk` with a partial index per embedder.
  *Needs verification* on real data (recall test with 2+ companies).

### M7. Backups live only on the VPS; off-site copy is a manual, undocumented-in-code step
- **Where:** `scripts/backup.sh:8` (`DIR=/backups`), `docker-compose.prod.yml:42` (`./backups:/backups` bind mount on
  the same host); `DEPLOY.md:128-129` only *suggests* an rclone cron.
- **Why:** a disk/VPS loss or a compromised host takes the database and every backup with it. Dumps are unencrypted and
  never verified (no `pg_restore --list` check), so a corrupt dump would only be discovered at restore time.
- **Fix:** ship the off-site copy as part of the backup service (rclone/restic to object storage with credentials in
  `.env`), encrypt at rest, add `pg_restore --list "$DIR/$DUMP" >/dev/null` after the dump and record it in
  `.backup-status.json`.

### M8. `scripts/ingest_knowledge.py` ignores tenancy: matches docs across companies and inserts without a company
- **Where:** `scripts/ingest_knowledge.py:38-51`. The script never sets `tenancy.current_company` nor calls
  `tenancy.remember_primary` / `primary_id` (no `tenancy` import at all).
- **Why:** with no company set, the ORM filter is off (`db/tenancy.py:64-72`), so
  `select(KnowledgeDoc).where(KnowledgeDoc.filename == path.name)` can match **another company's** document with the
  same filename and overwrite its `path`/`size` and re-index it with the repo file. For new files, `company_id` comes
  from `_default_company_id()` (`db/tenancy.py:39-40`) = `current_company or _primary_id`, both `None` in this process,
  so the INSERT writes NULL into the NOT NULL `knowledge_doc.company_id` and fails. Re-indexed files also leave the old
  stored file on disk. *Needs verification* (the script was not run, per audit rules).
- **Fix:** at the start of `main()`, resolve the primary company (`await tenancy.primary_id(db)`) or take a
  `--company` argument, and wrap the work in `tenancy.use_company(cid)`; delete the previous stored file when
  re-indexing.

### M9. Mission review lock is per process, but reviews can start in the API or the worker
- **Where:** `services/missions.py:30` and `missions.py:201-222` (`_review_locks: dict[int, asyncio.Lock]` guarding a
  read-modify-write of the `Mission.reviews` JSON); reviews are spawned by `commit_and_wake` in whichever process
  committed the status change (`runtime/queue.py:112-124`): the worker for agent runs, the API when the Board moves a
  task to review or a chat turn (API process) finishes a step.
- **Why:** in `RUN_MODE=worker` the API and worker are separate processes, so two reviews of the same mission can run
  concurrently and the later commit overwrites the other's `reviews` entry (the lost-update bug the lock was added for).
- **Fix:** lock in the database: `select(Mission).where(Mission.id == mid).with_for_update()` inside the review
  transaction (Postgres; harmless on SQLite), or `pg_advisory_xact_lock(mission_id)`.

---

## LOW

### L1. Migration 0012 downgrade is not reversible once companies exist
- **Where:** `alembic/versions/0012_multi_company.py:51-60`.
- **Why:** the downgrade recreates global unique constraints (`uq_agent_name`, `uq_skill_name`, `uq_lead_website_key`,
  ...). Every company created from the starter template gets the same agent names, so `create_unique_constraint` fails
  and `rollback.sh` cannot go below 0012; dropping `company_id` would also merge all companies' data. The upgrade
  (`0012:35-42`) also fails if company-scoped rows exist while `company` is empty (edge case).
- **Fix:** document 0012 as a one-way migration (raise a clear error in `downgrade()` when more than one company exists).

### L2. `enqueue_run` dedupe is check-then-insert
- **Where:** `runtime/queue.py:46-58`.
- **Why:** two concurrent enqueues for the same agent/trigger/task can both pass the `dup` SELECT and insert duplicate
  queued runs (and both pass the hourly cap). Impact is a wasted/skipped run, not corruption.
- **Fix:** partial unique index on `run (agent_id, trigger, coalesce(task_id, 0), md5(note)) WHERE status = 'queued'` and
  catch `IntegrityError`, or take `pg_advisory_xact_lock(agent_id)`.

### L3. Enum columns have no DB-level validation
- **Where:** all `Enum(..., native_enum=False)` columns (e.g. `models/work.py:67`, `models/agent.py:42`).
- **Why:** SQLAlchemy 2 does not create CHECK constraints for non-native enums by default, so the DB accepts any string.
  (This is also why adding `DeliverableKind.slides` needed no migration.) Raw SQL/scripts could write invalid values.
- **Fix:** acceptable; keep all writes through the ORM.

### L4. Most NOT NULL columns have only Python-side defaults
- **Where:** e.g. `created_at` (`db/base.py:52`), JSON list/dict columns, `Company.mission`.
- **Why:** inserts that bypass the ORM (psql, future scripts, `pg_restore` of partial data) must supply every value. All
  *added* columns already have `server_default` (see Summary); keep that rule for future migrations.

### L5. Dangling plain-integer references by design
- **Where:** `Message.run_id` (`models/chat.py:62`), `Approval.run_id`/`conversation_id` (`models/approval.py:28,30`),
  `HireRequest.conversation_id` (`models/hiring.py:36`), `Memory.task_id` (`models/knowledge.py:69`),
  `Task.depends_on` JSON (`models/work.py:78`), `LLMUsage.task_id/run_id/conversation_id` (`models/usage.py:20-22`).
- **Why:** these survive deletion of the referenced row; code reading them must tolerate missing targets (the usage
  ledger keeping history is intentional).

### L6. Missing single-column indexes on rarely used lookups
- `task.waiting_hire_id` (`services/missions.py:226`), `memory.task_id` (`services/memory.py:59`). Cheap to add with M4.

### L7. Substring searches can't use indexes
- `Message.content ILIKE '%q%'` (`api/chats.py:89-91`), lead search (`api/leads.py:67-69`), `history_search`
  (`tools/learning.py:107,114`). Sequential scans; fine now, add `pg_trgm` GIN indexes if chats grow large.

### L8. Backup script details
- `scripts/backup.sh:28`: the files archive is written in place (no `.partial` + `mv` like the dump), so a failed run can
  leave a truncated `files-*.tar.gz` that looks valid by name. Retention (`backup.sh:34-35`) correctly runs only after
  a successful backup.

### L9. Update window: old worker against new schema
- `scripts/update.sh:23`: `up -d --build` recreates api (which migrates on start) and worker; the old worker can briefly
  run against the migrated schema. Additive migrations make this harmless today; stop the worker first if a future
  migration renames/drops columns.

### L10. Deleting a company (or a chat) leaves its files on disk
- **Where:** `api/companies.py:130` (`delete(Company)`; the DB cascades to every scoped row), `api/chats.py:140-145`
  and `api/projects.py:126-130` (chat deletes), `api/tasks.py:206-209`.
- **Why:** `uploaded_file`, `knowledge_doc` and `deliverable` rows go away with the company, but the files under
  `FILES_DIR/uploads`, `knowledge`, deliverable paths stay forever (only single knowledge-doc delete unlinks its file,
  `api/knowledge.py:96`). Uploaded files are never deleted with their chat either (`uploaded_file` has no link to the
  conversation). A deleted client's documents therefore survive on disk and in every nightly files archive, which matters
  for a "delete all its data" promise to a client.
- **Fix:** before the company delete, collect `path` from `uploaded_file`, `knowledge_doc`, `deliverable`
  (`execution_options(all_companies=True)` + `company_id == id`) and unlink after commit; or store files under
  `FILES_DIR/<company_id>/…` and remove the folder. Add a periodic orphan-file sweep.

### L11. Shared JSON settings are overwritten whole
- **Where:** `api/engines.py:83,108,155,198`, `api/company.py:65`, `api/leads.py:179`, `api/companies.py:82` (each
  rewrites the whole `Company.settings_json`).
- **Why:** two admins saving different settings at the same time can lose one change (last write wins). Rare with
  4 users. **Fix:** `with_for_update()` on the company row in these endpoints, or a JSONB `jsonb_set` update.

### L12. Hard-delete cascades: correct today, but `conversation.agent_id` is `ON DELETE CASCADE`
- **Where:** `models/chat.py:37`, also `run.agent_id` (`models/work.py:129`), `memory.agent_id`, `eval_case.agent_id`,
  `inbox_item.agent_id`, `agent_revision.agent_id`.
- **Why:** agents are never hard-deleted (status `terminated`; no delete endpoint), and company delete is meant to wipe
  everything, so behaviour is right today. If an agent hard delete is ever added, it silently deletes every Board chat
  with that agent and its run history. Users are deactivated, never deleted (`api/users.py:75` only clears sessions);
  user FKs are CASCADE for private data (chats, projects, uploads, feedback, links) and SET NULL for audit fields
  (`decided_by`, `uploaded_by`, `owner_user_id`). Project delete moves chats to Recent or deletes them explicitly
  (`api/projects.py:121-134`). **Fix:** keep agent deletion soft; note it next to the model.

---

## Checked, no issue found
- Model ↔ migration drift (0 differences), FK `ondelete` parity (0 mismatches), downgrade path on an empty DB.
- `server_default` on NOT NULL columns added to existing tables (all present).
- `company_id` index + cascade on all 24 scoped tables; per-company unique constraints.
- pgvector: extension created and HNSW index built only on Postgres (`0006_knowledge.py:22-24,71-72`) and excluded from
  autogenerate (`alembic/env.py:28-34`); dumped/restored with the DB (same image in the backup service).
- `services/seed.py`: `ensure_company` / `seed_agents` only create when empty; no `create_all`/`drop_all` in app code;
  `scripts/create_user.py` only adds/resets/deactivates users.
- Backup retention (`backup.sh:34-35`) runs only after a successful backup, so failures never prune old backups;
  `update.sh` takes a backup before migrating.
