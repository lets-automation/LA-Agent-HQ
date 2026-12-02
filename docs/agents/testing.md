# Testing (routed)

Load when writing or fixing tests, chasing a flaky test, or changing e2e. A test is evidence only when a plausible
bug would make it fail. Adapted from Keld's testing playbook (minus fuzzing/OS matrices, which don't apply here).

## Rules

- **Bug fix → regression test first.** Show it fails on the unfixed code, then passes. If that's not possible, say why.
- **A test must fail if the behaviour is deleted** or replaced with a constant. Assertion-free tests, tests that only
  check a mock was called, and tests that re-implement the production logic as their oracle don't count.
- **Independent oracle:** exact values, HTTP status + plain-language message, DB rows, events, cost numbers, alert
  titles. For sensitive areas (approvals, tenancy, budget, keys) try a quick negative control: break the guard
  temporarily and confirm a test goes red, then restore.
- **Cover the edges** that apply: empty/none, limit and limit+1, wrong company, wrong role, paused company, budget
  used up, plan limited, malformed webhook payload, duplicate delivery.
- **No sleeps for synchronisation.** Await the observable condition (`await queue.wait_idle()`, Playwright
  `expect(...).toBeVisible()`); a timeout is only a kill switch.
- **A failing test you didn't write is a signal**, not noise: investigate or report; never delete, skip or loosen it.

## Backend (pytest)

- Per-test SQLite **file** with FKs on, `FakeRedis`, scripted `tests/fakes.FakeAnthropic` (autouse `llm` fixture).
  Never real network or real Claude in tests.
- Concurrent agents → script per agent (`script_for` / `respond_as`), never by global FIFO order.
- `company` fixture seeds the starter agents; `admin` / `staff` users; `login(client, email)`; unsafe requests need
  the `ORIGIN` header.
- Tracing tests: `obs.setup(exporter=InMemorySpanExporter())`, then `obs.shutdown()`.

## Frontend (Playwright e2e)

- `npm run e2e` starts `backend/tests/e2e_server.py` (fake Claude, `LLM_BACKEND=api`) on :8101 and `next dev` on :3001.
- Every test fails on a browser console error or uncaught exception — keep it that way.
- Tests share one database in order; a test that needs data should create it itself so it also passes alone
  (`npm run e2e -- -g "<name>"`).
- Prefer roles/labels over CSS selectors. Link names include badge counts (`Approvals 1`) — match with a regex.
- Screenshots land in `frontend/test-results/screens/`; look at the ones for the screen you changed.
