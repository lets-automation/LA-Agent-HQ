# Dependencies audit: LA Agent HQ (pre-launch)

Date: 2026-12-01 · Auditor: dependencies · Scope: `backend/requirements*.txt`, `backend/requirements.lock`, `backend/Dockerfile` (CLI pins), `frontend/package.json` + `package-lock.json`, `frontend/Dockerfile`, `docker-compose*.yml`, `.github/workflows/ci.yml`. Nothing in the project was changed. pip-audit ran from a throwaway venv in the session scratchpad.

## Summary

- **No known vulnerabilities.** `npm audit` reports 0 (all and production-only). `pip-audit` on `backend/requirements.lock` reports 0 across 93 pinned packages, none skipped, so every pinned version exists on PyPI.
- **Biggest risk: the versions tested locally are not the versions that ship.** The dev venv used for the pytest runs has `anthropic 1.13.0`, `pypdf 6.20`, `croniter 6.2.4` and `python-dateutil 2.9`. The image installs `anthropic 2.14.0`, `pypdf 7.2.0`, `croniter 7.0.0` and `python-dateutil 4.0.0`, plus 36 other version differences. CI would test the lock but has never run (no git remote).
- **The updated lock and requirements are uncommitted.** HEAD's lock lacks `faster-whisper`, `python-pptx`, `opentelemetry-*` and their transitive deps, and the code already imports them (`app/obs.py`, `services/export.py`).
- `redis` (the Python client) is held at 5.3.1 (released 2025-07-25; latest 8.2.0) by `arq`'s `redis<6` cap. `arq` has been in "maintenance only mode" since 2025-10-18: critical security fixes only.
- Base images use floating tags with no digest, and `scripts/update.sh` never pulls. Builds are not reproducible, and the `postgres` / `redis` / `caddy` services never get patch releases unless someone pulls by hand.
- Licences: no GPL or AGPL anywhere in the direct dependencies of either ecosystem. The few weak-copyleft items (LGPL libvips through sharp, MPL certifi and tqdm, LGPL FFmpeg inside the PyAV wheels) are fine for an internal commercial app. The Redis server image (7.4+) is under RSALv2/SSPLv1, which allows internal use.
- The Claude Code and Codex CLIs are pinned exactly (`2.1.332`, `0.172.0`).

## Raw audit counts

| Check | Command | Result |
|---|---|---|
| npm, all deps | `cd frontend && npm audit --json` | info 0 / low 0 / moderate 0 / high 0 / critical 0 (**total 0**); dependency counts: prod 397, dev 312, optional 88, total 746 |
| npm, production only | `npm audit --omit=dev` | `found 0 vulnerabilities` |
| Python lock | `pip-audit -r backend/requirements.lock --no-deps --disable-pip` (pip-audit 2.10.1) | `No known vulnerabilities found`; **93 audited, 0 vulns, 0 skipped** |
| npm outdated | `npm outdated` | 12 behind (see L1) |
| PyPI latest (`pip index versions`, py3.12 manylinux) | 30 direct + 4 dev deps | all on latest **except** `redis` 5.3.1 (8.2.0) and `anthropic` 2.14.0 (2.15.0); dev deps unpinned |
| Dev venv vs lock (dist-info `METADATA` vs `requirements.lock`) | read-only file comparison | 40 of 93 differ: 4 major, 32 minor/patch, 4 missing |

## Findings

### BLOCKER
None.

### HIGH

**H1. Local test runs use different dependency versions than the production image; the lock has never been tested by CI**
- Evidence: `backend/.venv/Lib/site-packages/*.dist-info/METADATA` compared with `backend/requirements.lock`:
  - Major-version differences: `anthropic` 1.13.0 vs **2.14.0** (lock:7), `pypdf` 6.20.0 vs 7.2.0 (lock:70), `croniter` 6.2.4 vs 7.0.0 (lock:18), `python-dateutil` 2.9.0.post0 vs 4.0.0 (lock:71).
  - Not installed in the venv: `faster-whisper`, `ctranslate2`, `av` (voice notes) and `uvloop`.
  - Minor differences include `fastapi` 0.143.0 vs 0.165.0, `starlette` 1.7.0 vs 1.10.0, `SQLAlchemy` 2.1.4 vs 2.1.9, `httpx2` 2.13.1 vs 2.17.0, `onnxruntime` 1.31.0 vs 1.32.0, `numpy` 2.4.6 vs 2.5.5, plus 26 more.
  - The cause is `backend/requirements.txt:12` `anthropic>=1.13` (the venv sits exactly on that floor) and the CLAUDE.md dev command `pip install -r requirements-dev.txt`, which skips `-c requirements.lock`.
  - CI (`.github/workflows/ci.yml:27,77`) does use the lock, but `git remote -v` prints nothing, so CI has never run. CLAUDE.md says the same: "runs once the repo is pushed to GitHub".
- Why: the LLM gateway (`client.beta.messages.stream`, `output_config`, `fallbacks`) is the core of the product, and it ships on an SDK major version the 149-test suite has not run against. The same applies to PDF upload extraction (pypdf 7), cron matching for heartbeats, duties and routines (croniter 7), and the FastAPI/Starlette upgrade. The lock header says these versions were "tested", but that refers to the live Docker check, not the test suite.
- Fix (before launch): run the suite once against the shipped versions: `pip install -r requirements-dev.txt -c requirements.lock` into a fresh venv on Python 3.12 (or inside the api image), then `pytest`. Change the CLAUDE.md dev command to include `-c requirements.lock`. Push to the remote so CI runs.

### MEDIUM

**M1. The updated lock and requirements are uncommitted; HEAD's lock lacks packages the code now imports**
- Evidence: `git status`: ` M backend/requirements.lock`, ` M backend/requirements.txt`, ` M frontend/package-lock.json`.
  - `git diff HEAD -- backend/requirements.lock` adds `av`, `ctranslate2`, `faster-whisper`, `python-pptx`, `pillow`, `xlsxwriter`, `requests`, `urllib3`, `charset-normalizer`, `googleapis-common-protos` and 7 `opentelemetry-*` packages.
  - `git diff HEAD -- backend/requirements.txt` adds `python-pptx`, `faster-whisper`, `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http`.
  - The imports already exist in code: `backend/app/obs.py:29-39` (opentelemetry), `backend/app/services/export.py:246-249` (pptx), `backend/tests/test_group_d.py:11` (`import pptx`).
  - The npm lock diff is `cross-spawn` 7.0.6 → 7.1.2.
- Why: `scripts/update.sh:19` deploys with `git pull --ff-only`. Deploying committed code would miss the new constraints, or the packages themselves if requirements.txt is left behind.
- Fix: commit requirements.txt, requirements.lock and package-lock.json together with the code that uses them (when the founder asks for a commit).

**M2. Loose, outdated floors in requirements.txt, mostly without upper bounds**
- Evidence: `backend/requirements.txt`: `anthropic>=1.13` (lock 2.14.0), `sqlalchemy[asyncio]>=2.0.36` (2.1.9), `huggingface_hub>=0.24` (2.5.0), `numpy>=1.26` (2.5.5), `pypdf>=5` (7.2.0), `croniter>=3` (7.0.0), `pydantic>=2.9` (2.14.4), `redis>=5.2`, `uvicorn[standard]>=0.30`. Only `fastapi<1`, `mcp<3`, `python-pptx<2`, `faster-whisper<2` and `opentelemetry-*<2` have caps. `requirements-dev.txt` (`pytest>=8`, `pytest-asyncio>=0.24`, `aiosqlite>=0.20`) has no lock.
- Why: these floors are the direct cause of H1. Without `-c requirements.lock`, a fresh install can resolve untested majors in both directions: the old anthropic 1.x or pypdf 5, or a future anthropic 3 or SQLAlchemy 3.
- Fix: raise the floors to the tested series with caps (e.g. `anthropic>=2.14,<3`, `sqlalchemy[asyncio]>=2.1,<2.2`, `pypdf>=7,<8`, `croniter>=7,<8`, `huggingface_hub>=2,<3`, `numpy>=2,<3`). Pin dev tools via the same `-c` or a `requirements-dev.lock`.

**M3. `redis` client held at an unmaintained 5.x by `arq`, which is in maintenance-only mode**
- Evidence:
  - Lock `redis==5.3.1` (`backend/requirements.lock:77`), uploaded 2025-07-25 according to PyPI. `pip index versions redis` returns 8.2.0.
  - arq 0.28.0 on PyPI: `requires_dist: redis[hiredis]<6,>=4.2.0`, and its description says "**In maintenance only mode**".
  - arq issue #510 (Samuel Colvin, 2025-10-18): the maintainers keep fixing "critical security issues" only. arq releases: 0.28.0 (2026-04-16), 0.27.0 (2026-02-02), 0.26.3 (2025-01-06).
- Why: the production worker (RUN_MODE=worker) depends on arq. The app is three redis-py majors behind on a line with no release in 16 months, so future redis-py fixes probably won't be backported. There are no CVEs today (pip-audit is clean).
- Fix: acceptable for launch. Watch arq #510. Plan an exit (some arq users are moving to TaskIQ; or write a small Redis-streams drain, since the queue is isolated in `runtime/queue.py` + `worker.py`). Whether redis-py 5.x still gets security backports was not confirmed (Needs verification).

**M4. Base images float, nothing pins a digest, and the update script never pulls**
- Evidence:
  - `backend/Dockerfile:2` `node:24-slim`, `backend/Dockerfile:4` `python:3.12-slim`.
  - `frontend/Dockerfile:1,6,16` `node:24-alpine`.
  - `docker-compose.yml:40` `pgvector/pgvector:pg16`, `docker-compose.yml:58` `redis:7-alpine`.
  - `docker-compose.prod.yml:14` `caddy:2.10`, `docker-compose.prod.yml:32` `pgvector/pgvector:pg16`.
  - `scripts/update.sh:23` runs `$COMPOSE up -d --build`, with no `docker compose pull` and no `build --pull`.
- Why: you get the downsides of both approaches. Builds are not reproducible: the Debian base, the Python or Node patch level and the pgvector version change silently whenever a machine first pulls a tag. And the server images (Postgres, Redis, Caddy) never get patch releases once pulled. For example, the Redis 7.x Lua RCE fix of late 2025 (CVE-2025-49844, fixed in 7.4.6/7.2.11) arrives only after a manual pull. Whether the local and VPS images contain that fix: Needs verification (`docker image inspect`; docker commands were out of scope). The backend also copies the Node binary from `node:24-slim` into `python:3.12-slim` (`backend/Dockerfile:16-17`), and the two float independently.
- Fix: pin patch version plus digest (e.g. `python:3.12.x-slim-<debian>@sha256:…`, `node:24.x-slim@sha256:…`, `node:24.x-alpine@sha256:…`, `redis:7.4.x-alpine@sha256:…`, `pgvector/pgvector:0.8.x-pg16@sha256:…`, `caddy:2.10.x@sha256:…`), bump them on purpose with Dependabot or Renovate (`docker` ecosystem), and add `docker compose pull` + `build --pull` to `scripts/update.sh`.

### LOW

**L1. `npm outdated`: 12 packages behind**
- Evidence: `@playwright/test` 1.64.0 → 1.65.1, `@tailwindcss/turbopack` 4.3.3 → 4.3.5, `@types/node` 20.19.43 (latest 26.6.11), `@types/react` 19.3.0 → 19.3.3, `@xyflow/react` 12.12.0 → 12.12.1 (major 13.0.3 exists), `cn` 0.4.0 (0.5.2), `eslint` 9.39.5 (10.16.0), `lucide-react` 1.55.0 → 1.85.0, `react`/`react-dom` 19.3.0 (exact pin in `frontend/package.json:22-23`; latest 19.3.1), `tailwindcss` 4.3.3 → 4.3.5, `typescript` 5.9.3 (7.0.2).
- Why: none has an advisory. Whether React 19.3.1 contains security fixes: Needs verification. `@types/node@^20` (`package.json:35`) does not match the Node 24 runtime.
- Fix: take the patch and minor bumps (react/react-dom 19.3.1, tailwind 4.3.5, playwright, lucide, `@types/node@^24`). Leave the eslint 10, TS 7 and xyflow 13 majors until after launch.

**L2. Slow-moving direct dependencies (last release more than 2 years ago)**
- Evidence (PyPI upload times): `openpyxl` 3.1.5 on 2024-06-28 (source on foss.heptapod.net), `python-pptx` 1.0.2 on 2024-08-07 (github.com/scanny/python-pptx). Both are the latest available versions.
- Why: both are stable and widely used, and neither is archived. They are only used for exports (xlsx/pptx) on content generated by the app. Risk is low, but fixes would arrive slowly.
- Fix: none needed now. Re-check at the next dependency review.

**L3. `setuptools` is missing from the lock (pip freeze drops it), so it floats**
- Evidence: `backend/requirements.lock:3` regenerates with `pip freeze --exclude-editable`. `pip freeze` leaves out pip, setuptools and wheel by default, and the lock has no `setuptools` line. `ctranslate2` (via faster-whisper) has historically declared `setuptools` as a runtime requirement (Needs verification for 4.9.1).
- Fix: `pip freeze --all --exclude-editable`, or move to `pip-compile`/`uv pip compile` (see L4).

**L4. Lock has no hashes**
- Evidence: pip-audit warning: "users are encouraged to fully hash their pinned dependencies". The lock contains `httpx2==2.17.0` / `httpcore2==2.17.0`, uploaded 2026-11-30, the day before the lock was generated. They are legitimate (Pydantic's continuation of httpx, BSD-3-Clause, required by `anthropic` 2.14.0: `httpx2<3,>=2.0.0`), which shows the lock picks up brand-new uploads.
- Fix: `pip-compile --generate-hashes` (or `uv pip compile --generate-hashes`) and `pip install --require-hashes`.

**L5. Global CLI installs pin only the top-level package**
- Evidence: `backend/Dockerfile:19-22`: `ARG CLAUDE_CODE_VERSION=2.1.332`, `ARG CODEX_VERSION=0.172.0`, `npm install -g @anthropic-ai/claude-code@… @openai/codex@…`.
- Why: the exact pins are good. `npm install -g` has no lockfile, though, so transitive and optional platform packages resolve at build time. Whether these are the latest CLI versions was not checked (`npm view` is outside the allowed commands, so Needs verification).
- Fix: acceptable. Bump deliberately, and consider `--ignore-scripts` if the CLIs work without postinstall.

**L6. CI dependency hygiene**
- Evidence: `.github/workflows/ci.yml:25,69` `cache-dependency-path: backend/requirements*.txt` misses `requirements.lock`. `ci.yml:27` installs `ruff` unpinned. Actions are pinned by major tag only (`actions/checkout@v4`, `setup-python@v5`, `setup-node@v4`, `upload-artifact@v4`). There is an npm audit step (`ci.yml:58`) but no Python audit step.
- Fix: add `backend/requirements.lock` to the cache key, pin `ruff==…`, add `pip-audit -r requirements.lock --no-deps --disable-pip`, and optionally SHA-pin the actions.

**L7. Frontend: CLI-sized and pre-1.0 packages in production `dependencies`**
- Evidence: `frontend/package.json:27` `"shadcn": "^4.21.4"` (lock 4.23.1). It is used only for `@import "shadcn/tailwind.css"` (`frontend/src/app/globals.css:3`), but it brings in the whole shadcn CLI, which is a large part of the 397 "prod" dependencies npm counts. `frontend/package.json:17` `"cn": "^0.4.0"` (repository `github.com/shadcn-ui/cn`, MIT, pre-1.0) is imported in every `components/ui/*` file.
- Why: Next standalone output traces only imported files, so the runtime image is unaffected. The cost is a bigger audit and supply-chain surface in the build stage, plus a 0.x API that may change between minor versions.
- Fix: optional. Copy the shadcn CSS into `globals.css` and drop the dependency, or move `shadcn` to devDependencies if the build tolerates it. Pin `cn` with `~0.4.0` until it reaches 1.0.

**L8. Local `node_modules` has extraneous packages (dev machine only)**
- Evidence: `npm ls --depth=0` marks `@emnapi/core`, `@emnapi/runtime`, `@emnapi/wasi-threads`, `@img/sharp-wasm32`, `@napi-rs/wasm-runtime` and `@tybys/wasm-util` as `extraneous`. Docker and CI use `npm ci`, so they are unaffected.
- Fix: run `npm ci` locally when convenient.

## Licences (direct dependencies)

**npm** (`license` field in `package-lock.json`):
- Production: MIT for `@base-ui/react`, `@dnd-kit/core`, `@xyflow/react`, `cn`, `next`, `next-themes`, `react`, `react-dom`, `react-markdown`, `rehype-highlight`, `remark-gfm`, `shadcn`, `sonner`, `swr` and `tw-animate-css`. Also `class-variance-authority` Apache-2.0, `highlight.js` BSD-3-Clause, `lucide-react` ISC.
- Dev: MIT, except Apache-2.0 for `@playwright/test` and `typescript`.
- The only copyleft in the full tree is `@img/sharp-libvips-*` (LGPL-3.0-or-later), an optional, dynamically linked image-optimizer dependency of Next. That is fine for an internal app.

**Python** (dist-info `License` / `License-Expression` from the dev venv; licences don't change between these versions):
- MIT: fastapi, SQLAlchemy, alembic, pydantic, pydantic-settings, redis, arq, PyYAML, python-docx, openpyxl, croniter, onnxruntime, pgvector, mcp, python-pptx, pillow (MIT-CMU).
- BSD-3-Clause: uvicorn, pypdf, httpx, httpx2, lxml, numpy (BSD-3 plus permissive bundles).
- Apache-2.0: asyncpg, bcrypt, python-multipart, tzdata, tokenizers, huggingface_hub, opentelemetry-*.
- Other: `anthropic` Apache-2.0 at 2.14.0 per PyPI (MIT at 1.13.0 in the venv); `email-validator` Unlicense; `xlsxwriter` BSD-2-Clause.
- `faster-whisper` and `ctranslate2` are MIT; `av` (PyAV) is BSD-3-Clause, and its wheels bundle LGPL FFmpeg libraries. This group comes from upstream metadata, not read locally because they are not in the venv: Needs verification.
- Weak copyleft (file-level, unmodified use is fine): `certifi` MPL-2.0, `tqdm` MPL-2.0 AND MIT.

**Server images:** `redis:7-alpine` resolves to Redis 7.4.x, which is dual-licensed RSALv2/SSPLv1 (no longer BSD). Internal use is allowed; offering Redis itself as a service is not. If you want an OSI-licensed option, use Valkey (`valkey/valkey:8-alpine`) or Redis 8 (AGPLv3 option). Postgres (PostgreSQL licence), pgvector (PostgreSQL licence) and Caddy (Apache-2.0) are fine.

**Verdict:** no GPL or AGPL in direct dependencies, so there is no licence blocker for a commercial internal app.

## Not verified (out of scope or no access)
- Patch level of the locally pulled `redis` / `postgres` / `caddy` images (docker commands not allowed).
- Latest Claude Code and Codex CLI versions (`npm view` not allowed).
- Whether redis-py 5.x still receives security backports; React 19.3.1 release content; `setuptools` as a runtime requirement of ctranslate2 4.9.1.
- Licence metadata of `faster-whisper`, `ctranslate2` and `av` read locally (they are not installed in the dev venv).
