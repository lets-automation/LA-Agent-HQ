---
name: pre-launch-audit
description: Full go-live readiness audit of the whole project — finds incomplete features, bugs, security holes, config/env gaps and missing launch items, then writes docs/LAUNCH_AUDIT.md with a prioritised fix list. Use before going live, or when asked "is this ready to launch?"
---

# Pre-Launch Audit

Goal: nothing half-built, broken or unsafe reaches production. Audit the WHOLE codebase, not just recent changes. Do not fix anything until the report is written and the user approves (except trivial typos).

## Phase 0 — Map the project (do this first)
1. Read README, CLAUDE.md, package.json / requirements.txt / pyproject.toml, docker files, CI config, .env.example.
2. Write down: stack, entry points, every route/page/API endpoint, every DB table/model, every external service (payments, email, AI APIs, storage, auth).
3. List every user-facing feature you can find. This list is the checklist for Phase 2.

## Phase 1 — Make it run (hard gate)
Run and record exact output for each (use the project's real commands):
- Clean install of dependencies
- Production build (`npm run build`, `python -m build`, `docker build`, etc.)
- Linter + type checker (eslint/tsc, ruff/mypy, etc.)
- Full test suite
- Start the app locally and confirm it boots with no errors in the logs
Any failure here is a **BLOCKER**.

## Phase 2 — Incomplete-feature sweep
Search the codebase for signs of unfinished work and list every hit with file:line:
- `TODO`, `FIXME`, `HACK`, `XXX`, `NotImplemented`, `pass  #`, `throw new Error("not implemented")`
- Placeholder text: "lorem ipsum", "coming soon", "test", "dummy", "example.com", "John Doe"
- Hard-coded/mock data, fake API responses, `if (true)`, commented-out blocks
- Buttons/links with no handler or `href="#"`, empty pages, routes that 404
- `console.log`, `print()`, `debugger`, leftover debug endpoints
- Every feature from Phase 0: does it work end to end (UI → API → DB → back)? Mark each ✅ / ⚠️ partial / ❌ missing.

## Phase 3 — Parallel deep audits
Spawn subagents in parallel (one Task call each, single message). Each writes findings to `.claude/audits/<NAME>.md` with severity, file:line, why it matters, suggested fix.

| Agent | Checks |
|---|---|
| security | OWASP Top 10, auth/authorization on every endpoint, IDOR, SQL/NoSQL injection, XSS, CSRF, SSRF, file-upload checks, secrets in code or git history, CORS, rate limiting, prompt injection if LLMs are used |
| bugs | runtime errors, null/undefined paths, race conditions, unhandled promises/exceptions, wrong status codes, timezone/currency/number bugs, edge cases (empty, huge, unicode input) |
| error-handling | every external call has timeout + retry + user-friendly failure; no stack traces shown to users; 404/500 pages exist |
| config-env | every env var used in code exists in .env.example and prod; no dev URLs/keys in prod config; debug mode off; HTTPS; security headers |
| database | migrations up to date and reversible, indexes on queried columns, N+1 queries, backups configured, no destructive seed scripts in prod path |
| performance | slow queries, unbounded lists (no pagination), large bundles/images, missing caching, memory leaks |
| dependencies | `npm audit` / `pip-audit`, outdated or abandoned packages, licence issues, lockfile committed |
| frontend-ux | mobile responsiveness, loading/empty/error states, form validation, accessibility basics, broken images/links, favicon, page titles/meta/OG tags |

If a browser MCP (e.g. Playwright) is available: open the running app and click through every main user flow (signup, login, core feature, payment, logout). Report console errors and failed network requests.

## Phase 4 — Go-live checklist
Mark each ✅ / ❌ / N/A:
- Production domain, SSL, redirects (http→https, www)
- Error tracking (e.g. Sentry) and logging in place; uptime monitor
- Database backup + tested restore
- Rate limits / cost caps on paid APIs (LLM, SMS, calling)
- Admin accounts secured, default passwords changed
- Emails: sending domain verified (SPF/DKIM), templates tested
- Privacy policy, terms, contact page
- Analytics installed
- Rollback plan: how to revert a bad deploy in minutes

## Phase 5 — Report
Write `docs/LAUNCH_AUDIT.md`:
1. **Verdict**: READY / READY WITH FIXES / NOT READY — one sentence why
2. **Blockers** (must fix before launch)
3. **High** (fix this week)
4. **Medium / Low** (after launch)
5. Feature completeness table from Phase 2
6. Go-live checklist from Phase 4
7. **Fix plan**: ordered list, each item small enough for one commit

Rules: every finding needs file:line evidence — no guesses. Verify a finding before reporting it (re-read the code) to avoid false positives. Then ask the user which items to fix; fix BLOCKERS first, re-run Phase 1 after every batch of fixes.
