# Learnings log

Non-obvious facts that cost time once. Grep for your area before working; don't read it top to bottom.
One line each, newest last: `- YYYY-MM-DD [area] fact. (evidence: path, command or test)`.
Areas: `backend`, `db`, `llm`, `cli`, `frontend`, `e2e`, `docker`, `shell`, `deps`, `ci`, `integrations`.
When this passes ~40 entries, move stable facts into the architecture map or a playbook and delete them here.

## Log

- 2026-10-12 [shell] In Git Bash, prefix `docker compose exec/cp` commands that use container paths with `MSYS_NO_PATHCONV=1`, or `/app/...` gets rewritten to a Windows path. (evidence: CLAUDE.md known issues)
- 2026-11-30 [shell] Bash heredocs with backslashes/quotes get mangled by the tool layer; write a small Python script to the scratchpad (or use the Edit tool) for multi-line source edits. (evidence: repeated failed heredoc edits)
- 2026-11-30 [frontend] Next.js 16: middleware is `src/proxy.ts`; read `frontend/node_modules/next/dist/docs/` before using an API. shadcn here uses Base UI: triggers take `render`, not `asChild`; `<Button render={<Link/>}>` logs a nativeButton error, use `buttonVariants()` on `<Link>`. (evidence: CLAUDE.md frontend conventions)
- 2026-11-30 [db] Tests: the first pooled SQLite connection missed `PRAGMA foreign_keys`; `set_engine` must run before `create_all`. (evidence: tests/conftest.py)
- 2026-11-30 [e2e] `tests/e2e_server.py` must pin `LLM_BACKEND=api`, otherwise it inherits `claude-cli` from `.env` and every flow hangs. (evidence: tests/e2e_server.py)
- 2026-12-01 [frontend] `next build` with a custom `NEXT_DIST_DIR` appends `<dir>/types/**` paths to `tsconfig.json`; restore it after the build (`git checkout -- frontend/tsconfig.json`). (evidence: commit 274dacb)
- 2026-12-01 [e2e] Inside a JS template literal `\d` becomes plain `d`; write `\\d` when building a RegExp from a template string. (evidence: e2e/smoke.spec.ts nav sweep)
- 2026-12-01 [e2e] Sidebar link accessible names include badge counts (`Approvals 1`); exact-name matches fail only in full-suite runs. (evidence: e2e flow 7)
- 2026-12-01 [backend] FastAPI here nests routers (`_IncludedRouter`), so `app.routes` doesn't list endpoints; use `app.openapi()["paths"]`. (evidence: live API sweep)
- 2026-12-01 [backend] Alerts dedupe by `key`; never hard-delete one to "remove" it or it fires again — set `dismissed_at`. (evidence: tests/test_work.py)
- 2026-12-01 [docker] `docker compose build` of the backend can exceed 15 min (pip + faster-whisper/onnx); run it in the background with no timeout. The image's code lives at `/app/backend` (use `-w /app/backend -e PYTHONPATH=/app/backend` for ad-hoc scripts). (evidence: Group D/E rebuilds)
- 2026-12-01 [deps] `npm audit` advisories appear between sessions (Next image optimizer, cross-spawn); re-run `npm audit --omit=dev` before every release. (evidence: Group A, 2026-12-01 check)
- 2026-12-02 [docker] In the api container `HOME` is the persistent `cli` volume: `pip install` there lands in `/data/cli/home/.local` and is imported by the live app. Run ad-hoc installs only in a throwaway venv (`python -m venv --system-site-packages /tmp/v`). (evidence: LAUNCH_AUDIT run, cleaned up)
- 2026-12-02 [db] `pg_restore --clean` into a live schema fails once an update added tables with foreign keys (and leaves it half-restored); restore into a freshly created database instead. (evidence: scripts/restore.sh, rehearsal on a throwaway pgvector container)
- 2026-12-02 [backend] Same-uid child processes (the subscription CLIs) can read the app's `/proc/<pid>/environ` unless the app is non-dumpable (`app/hardening.py`). (evidence: tests/test_launch_fixes.py H3, runs in the Linux image)
- 2026-12-02 [frontend] Several frontend files have CRLF line endings: string-replace edits must match `\r\n` (or use the Edit tool). (evidence: memory-notes, mission-card, agent-form edits)
- 2026-12-02 [backend] Writes in the UI go through `lib/api.ts`, which joins an identical in-flight write (method+path+body) instead of sending it twice; don't add per-button busy flags for that. (evidence: frontend/src/lib/api.ts)
- 2026-12-02 [backend] Tamper tests must change a character to a *different* one: `code[:-1] + "x"` silently equals the code ~1/64 of the time (random HMAC endings). (evidence: tests/test_phase_b.py telegram link check)
- 2026-12-02 [frontend] The repo has no Prettier config; its style is about `prettier --print-width 160 --object-wrap collapse`. Prettier at its default width re-wraps whole files: use those flags or none. (evidence: Today build, 8 files re-wrapped and restored)
- 2026-12-02 [frontend] SWR doesn't refetch on remount within 2 s of the last fetch (dedupe), so a page you return to can show data from before your action. Call `mutate(key)` for the other page's key when the change happens (it also clears the dedupe); don't wait for the poll. (evidence: e2e flow 2 trace, `/api/today` after a hire card)
