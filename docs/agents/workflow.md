# Workflow (routed)

Load for a non-trivial feature, a change in a sensitive area, a dependency change, or a release/Docker step.
`CLAUDE.md` rules always apply; this file adds the procedure. Adapted from the Keld agent workflow, scaled to a
one-founder internal app: no tracker claims, worktrees, review bots or merge automation.

## The loop (one concern at a time)

1. **Understand.** Re-read the request; find the owning code (architecture map), the relevant guide in `docs/`, and
   grep `docs/agents/learnings.md` for the area. Check `git status` so you don't build on someone's half-done work.
2. **Plan (features only).** For anything bigger than a bug fix, write a short plan before code: goal and non-goals,
   acceptance checks (given / when / then, each one testable), touched areas, migration yes/no, test plan.
   Show it to the founder when it changes a hard rule, money, external actions or data shape; otherwise proceed.
   Inside an already agreed plan (a phase/group the founder approved), keep going without asking "next".
3. **Break it down.** For a non-trivial design or a bug diagnosis, split the problem into small parts that can each
   be checked on their own (owner, input/output, how it fails, the observable that proves it). Decide only after each
   part is proven, unknown, or named as a blocker; if the answer contradicts a proven part, fix the model.
4. **Implement.** Reuse the owner; tests with the change (for a bug, the failing test first). Write the Alembic
   migration for every model change. New settings go in `config.py` + `.env.example` with a comment.
5. **Verify.** Run the verification floor from `CLAUDE.md` and paste the real output. Run the e2e suite for UI work.
   For Docker-visible changes rebuild in the background (`docker compose build api worker web`, no timeout) and check
   `/health` + `alembic current`.
6. **Self-review.** Re-read the whole diff: dead code, duplicated helpers, drive-by refactors, stale docs, secrets,
   hard-rule drift, missing migration, missing test. Answer: what existing code did I reuse; if I replaced something,
   why wasn't reuse enough?
7. **Report.** What changed (why, not a file list), the commands run with counts, what was not verified, any
   follow-ups. Add the history line and any learning. Do not commit or push unless asked.

## Sensitive areas (call out + test every time)

| Area | Why | Owner |
|---|---|---|
| Model access / engines / keys | Hard rule 1: client companies never touch the founder's key or subscription; no OAuth tokens in app code | `llm/gateway.py`, `llm/cli_backend.py`, `services/engines.py` |
| Budget and usage ledger | Hard rule 3: every call logged, refused when over budget | `llm/gateway.py`, `llm/pricing.py` |
| External actions / approvals | Hard rule 5: nothing leaves the building without Board approval | `runtime/executor.py`, `services/approvals.py`, tools with `side_effect="external"` |
| Tenancy | One company must never see another's rows | `db/tenancy.py`, raw SQL in `rag/store.py` |
| Auth, CSRF, rate limits, webhooks | Internal-only app on the internet | `services/auth.py`, `main.py` middleware, `api/integrations.py` |
| Heartbeats / scheduler | Hard rule 6: no LLM call without work | `runtime/scheduler.py`, `runtime/runner.py` |
| Migrations | Data loss is not reversible | `backend/alembic/versions/` (`alembic check` must be clean) |
| New dependency | Supply chain, image size, licences | see below |

## Dependencies

- Check the registry for the current version (`pip index versions <pkg>`, `npm view <pkg> version time`) and read the
  release notes; for a major bump read the migration guide. A local `--version` only proves what is installed.
- Prefer the standard library or an existing dependency; say why it isn't enough.
- Update manifests and locks together: `requirements.txt` + regenerate `backend/requirements.lock` from the image
  (command in its header); `package.json` + `package-lock.json` via npm. Run `npm audit --omit=dev` (must be 0).
- A version bump is its own change, not part of a feature. Failures it causes are migration work, never skipped tests.

## Founder-facing guides

A new capability the founder must set up (tokens, webhooks, sign-in) gets a short guide in `docs/` written for the
founder: what it does, the exact steps, how to check it works, what it costs. Link it from Settings when possible.
