# Config / env audit: LA Agent HQ (pre-launch)

Auditor: CONFIG-ENV · 2026-12-01 · read-only (only this file written). No `.env` values were printed or copied.

## Summary

The deployment config is mostly sound. In production only Caddy is public (80/443). Postgres, Redis, the API and
the web app bind to `127.0.0.1`. HTTPS comes from Caddy, which also sets HSTS and redirects HTTP to HTTPS (its
default for a domain site with port 80 open). Cookies are httpOnly + SameSite=Lax, and Secure when
`APP_ENV=production`. `AUTO_APPROVE_HIRES` defaults to false. `MAX_USERS=4` is enforced. The CLI subprocess gets
a minimal env. The web container gets no secrets. Every `Settings` field is used in code.

Main gaps:
1. **The Telegram bot token is written to the logs.** httpx logs every request URL at INFO, and the token is part
   of the URL. This breaks hard rule 2.
2. **No Content-Security-Policy** in FastAPI, Next.js or Caddy.
3. **The prod compose does not force `APP_ENV=production`.** If it is forgotten, cookies are not Secure and the
   `SESSION_SECRET` check is skipped.
4. **MCP `${ENV_VAR}` references can name any server secret.** Examples: `ANTHROPIC_API_KEY`, `SESSION_SECRET`,
   `DATABASE_URL`, other companies' keys. This also works through template import.
5. **`/api/docs` and `/api/openapi.json` are public in production.**
6. **No check against the example Postgres password.**
7. **Secrets in URLs end up in the access logs**: routine webhook tokens and the Meta verify token.

Severity counts: BLOCKER 0 · HIGH 1 · MEDIUM 5 · LOW 10.

---

## Findings

### BLOCKER
None found.

### HIGH

**H1. The Telegram bot token is logged at INFO on every Bot API call (hard rule 2: "Never log secrets").**
- Evidence:
  - `backend/app/services/telegram.py:71`: `_http().post(f"{API}/bot{token}/{method}", ...)`. `:335` does the same
    for file downloads (`/file/bot{token}/...`).
  - `backend/app/main.py:52` sets the root logger to INFO with `logging.basicConfig(level=logging.INFO, ...)`.
    `backend/app/worker.py:36` does the same in the worker.
  - No code lowers the `httpx` logger: grep for `setLevel` / `getLogger("httpx")` finds nothing in `backend/app`.
  - httpx logs `'HTTP Request: %s %s ...'` with the full `request.url` at INFO. Verified in the dev venv's httpx
    0.28.1 (`httpx/_client.py:1025-1031`, `:1740-1746`). The image lock pins `httpx==0.29.0`
    (`backend/requirements.lock:38`): **Needs verification** that 0.29 keeps this log line (very likely).
- Why: Telegram long polling runs all the time in the API process (`main.py:89-93`). So
  `docker compose logs api` shows the bot token over and over. Anyone with log access, or any log shipper, gets
  full control of the bot: they can read or steal updates and send messages to admins as the bot.
- Fix: in `main.py` (and `worker.py` `startup`), add
  `logging.getLogger("httpx").setLevel(logging.WARNING)` and the same for `"httpcore"`. Optionally add a
  log-redaction filter for `/bot<token>`. Also rotate the bot token after the fix, because old logs (5 × 10 MB per
  container) may already contain it.

### MEDIUM

**M1. No Content-Security-Policy anywhere.**
- Evidence:
  - `backend/app/main.py:56-61`: `SECURITY_HEADERS` = nosniff, X-Frame-Options, Referrer-Policy and
    Permissions-Policy, but no CSP.
  - `frontend/next.config.ts:19-31`: same four headers, no CSP.
  - `Caddyfile:6-12`: HSTS, nosniff, XFO, Referrer-Policy, no CSP.
- Why: the UI renders LLM output and web-fetched content as Markdown. react-markdown escapes raw HTML (no
  `rehype-raw` or `dangerouslySetInnerHTML` in `frontend/src`), so this is defence in depth, not an open hole. A
  CSP would limit the damage of any future XSS in a session-cookie app that can approve external actions.
- Fix: add a CSP in Caddy, which covers both upstreams. For example: `default-src 'self'; script-src 'self'
  'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self';
  frame-ancestors 'none'; base-uri 'self'; form-action 'self'`. Tighten `script-src` with nonces through
  `src/proxy.ts` later. Test the Next.js 16 inline bootstrap scripts first: **Needs verification**.

**M2. The prod compose does not force `APP_ENV=production`, so Secure cookies and the secret check depend on a
manual edit.**
- Evidence:
  - `.env.example:6` has `APP_ENV=development`.
  - `backend/app/config.py:141-142`: `is_production` = `app_env == "production"`.
  - `backend/app/api/auth.py:46-47`: `secure=s.is_production`. `backend/app/api/companies.py:97` does the same.
  - `config.py:159-165`: the 32+ character `SESSION_SECRET` check runs only in production.
  - `docker-compose.prod.yml:12-45` sets no `APP_ENV` for api or worker. Only `DEPLOY.md:58` tells you to set it.
- Why: if it is forgotten on the VPS, the `hq_session` cookie has no Secure flag. A first visit to `http://`
  (before the HSTS header is cached) sends the session cookie in cleartext before Caddy's redirect. The
  example-secret check is also skipped.
- Fix: in `docker-compose.prod.yml`, override `api` and `worker` with `environment: { APP_ENV: production }`.
  Optionally also set `ALLOWED_ORIGINS: https://${HQ_DOMAIN}` there (see L4).

**M3. MCP `${ENV_VAR}` references accept any variable in the process env, including core app secrets and other
companies' keys.**
- Evidence:
  - `backend/app/services/mcp.py:34`: `ENV_REF = ^\$\{([A-Z][A-Z0-9_]{1,80})\}$`, with no deny or allow list.
  - `mcp.py:69-77`: `_expand` returns `os.environ[name]` for any name.
  - `mcp.py:107-109`: stdio env.
  - Docker exports the whole `.env` into api and worker (`docker-compose.yml:20`, `env_file: .env`).
  - Template import adds MCP apps with any refs: `backend/app/services/templates.py:167-180`.
- Why: an admin, or an imported template followed by one click on Refresh, can send
  `Authorization: ${ANTHROPIC_API_KEY}`, `${SESSION_SECRET}`, `${DATABASE_URL}` or `${ROUTINE_FIRE_TOKEN}` to any
  URL or stdio command. A client company's MCP app can also use the founder's `ANTHROPIC_API_KEY`, which goes
  against hard rule 1. A stdio command also runs as the app user with `HOME=/data/cli/home`, so it can read the CLI
  logins on the `cli` volume (`backend/Dockerfile:25,31`). Admin-only (`backend/app/api/mcp.py:66`), so MEDIUM.
- Fix: deny names that belong to `Settings`, plus `POSTGRES_PASSWORD`, `DATABASE_URL`, `*_ANTHROPIC_API_KEY`,
  `SESSION_SECRET`, `ROUTINE_FIRE_TOKEN` and `TELEGRAM_*`/`SLACK_*`/`DISCORD_*`/`WHATSAPP_*`. Or require a prefix
  such as `MCP_`. Apply the same check in `check_secret_refs`, so the template import path is covered too.
  Consider a separate `HOME` for stdio MCP processes.

**M4. API docs and the OpenAPI schema are public in production.**
- Evidence:
  - `backend/app/main.py:104`: `docs_url="/api/docs", openapi_url="/api/openapi.json"`, set unconditionally.
  - `Caddyfile:18-23` routes every `/api/*` to FastAPI.
  - `frontend/src/proxy.ts:17` excludes `api` from the login redirect.
- Why: anyone on the internet gets a full map of the routes, including the webhook endpoints
  (`/api/routines/hooks/{token}`, `/api/integrations/whatsapp/*`). Swagger UI also loads from a CDN, which would
  clash with a strict CSP (M1).
- Fix: set `docs_url=None, openapi_url=None` when `get_settings().is_production` (or serve them only to admins).

**M5. No guard against the example Postgres password.**
- Evidence:
  - `.env.example:16-17`: `POSTGRES_PASSWORD=change-me-db-password`.
  - `docker-compose.yml:22,46`: `${POSTGRES_PASSWORD:?...}` only requires the value to be non-empty.
  - `config.py:159-165`: `require_secrets` checks only `SESSION_SECRET`.
- Why: an operator can launch with the documented example password. Postgres is not public (it binds to
  127.0.0.1 and the Docker network), but any compromised container or host user then has a known password to all
  company data.
- Fix: in `require_secrets`, refuse to start in production if `database_url` contains `change-me`. Optionally add
  the same check to `scripts/update.sh`.

### LOW

**L1. Secret tokens in URLs are written to the access logs.**
- `backend/app/api/routines.py:140`: `POST /hooks/{token}`. The secret is in the path.
- `backend/app/api/integrations.py:84`: `hub.verify_token` is in the query string. This is defined by Meta and
  happens once at setup.
- Caddy logs every request URI (`Caddyfile:30-33`, `log { output stdout }`). Uvicorn's access log is on by
  default and includes the path and query (`backend/Dockerfile:39`, no `--no-access-log`).
- Fix: accept the routine token in a header (`X-Hook-Token`) as well, and recommend that. Or add a Caddy log
  filter, e.g. `format filter { request>uri regexp "hooks/[^/?]+" "hooks/REDACTED" }`, and run uvicorn with
  `--no-access-log` (Caddy already logs requests).

**L2. `--forwarded-allow-ips '*'` trusts any X-Forwarded-For.**
- `backend/Dockerfile:39`. Uvicorn 0.54/0.55 takes the **leftmost** XFF entry when it trusts everything
  (`uvicorn/middleware/proxy_headers.py:176-177`).
- Rate limits key on that value: `backend/app/services/ratelimit.py:47-48`, login at `api/auth.py:39`.
- Behind Caddy this is safe, because Caddy replaces untrusted incoming XFF. Anything else on the Docker network,
  or local dev, can spoof the client IP and bypass the login limit.
- Fix: set `--forwarded-allow-ips` to the compose network CIDR, or define a fixed subnet in compose and trust
  only that.

**L3. Uvicorn must stay at one worker (this is a constraint, not a bug).**
- `backend/Dockerfile:39` sets no `--workers`, which is good. Telegram long polling (`main.py:89-93`), the
  in-memory CLI login sessions and the Slack/Discord sockets all assume one API process. A second worker would
  run two pollers (Telegram 409 conflicts) and lose login sessions.
- Fix: add a comment next to the CMD saying "do not add --workers".

**L4. `ALLOWED_ORIGINS` is not derived from `HQ_DOMAIN`.**
- `.env.example:12` defaults to localhost. `docker-compose.prod.yml` has no override.
- It fails closed (every POST returns 403, see `DEPLOY.md:164`), so this is a launch-day trap rather than a
  security hole.
- Fix: set `ALLOWED_ORIGINS: https://${HQ_DOMAIN}` in the prod override.

**L5. Backup files are world-readable on the host.**
- `scripts/backup.sh:5-12` sets no `umask`. It runs as root in the `backup` container and writes to the
  `./backups` bind mount (`docker-compose.prod.yml:42`), so dumps get mode 0644.
- Fix: add `umask 077` at the top of `backup.sh`, and `chmod 700 backups` in `DEPLOY.md`.

**L6. Redis has no password.**
- `docker-compose.yml:61` runs plain `redis-server --appendonly yes`. It binds to 127.0.0.1 and the Docker
  network only.
- Fix (defence in depth): add `--requirepass ${REDIS_PASSWORD}` and use `redis://:pw@redis:6379/0`.

**L7. Caddy has no ACME email.**
- `Caddyfile:5` has no global `{ email ... }` block, so you get no certificate-expiry or problem notices.
- Fix: add `{ email {$ACME_EMAIL} }` and document `ACME_EMAIL` in `.env.example`.

**L8. The log level is fixed at INFO and cannot be changed.**
- `main.py:52` and `worker.py:36` hard-code INFO. There is no `LOG_LEVEL` setting.
- Fix: add `log_level: str = "INFO"` to `Settings` and `.env.example`.

**L9. Some settings are missing from `.env.example`, and a few keys lack their own comment.**
- `config.py` fields with no `.env.example` entry:
  - `SESSION_DAYS` (`:28`)
  - `SCHEDULER_ENABLED` (`:51`)
  - `CLAUDE_CLI_PATH` / `CODEX_CLI_PATH` (`:119-120`). The error at `backend/app/llm/cli_backend.py:296-302`
    tells users to "set the CLI path in .env".
  - `WEB_HELPER_MODEL` (`:136`)
  - `CONFIG_DIR` (`:109`)
  - `APP_VERSION` (`:22`, set by the build; `docker-compose.yml:16`)
- `model_config extra="ignore"` (`config.py:19`) silently drops misspelled keys, e.g. `AUTO_APPROVE_HIRE`.
- Keys in `.env.example` with no comment of their own: `MAX_USERS` (`:13`), `MODEL_*` (`:26-28`),
  `MONTHLY_BUDGET_USD` (`:29`), `MAX_AGENTS`…`MAX_RUN_MINUTES` (`:42-45`), `COMPANY_NAME`/`TIMEZONE` (`:101-102`).
- Fix: add the missing keys, commented out, with one-line comments. Optionally log a startup warning for unknown
  keys in `.env` that look like settings.

**L10. Small consistency items.**
- (a) `backend/app/llm/gateway.py:74-75` tells users to "restart the api and worker" after adding a client key.
  `docker compose restart` does **not** re-read `env_file`; you need `up -d`, which is what `docs/companies.md:27`
  says. Change the message to "run `docker compose up -d api worker`".
- (b) The Next.js image optimizer (`/_next/image`) stays on although nothing uses `next/image` (no matches in
  `frontend/src`). Set `images: { unoptimized: true }` in `frontend/next.config.ts` to remove the endpoint.
- (c) OTel: `backend/app/obs.py:41` builds `OTLPSpanExporter()` from `os.environ`, but `Settings` also reads the
  `.env` file. In local dev without Docker, the endpoint turns tracing on while the exporter falls back to its
  default `localhost:4318`. **Needs verification.** Docker is fine because `env_file` exports the variable.
- (d) The service docs say `docker compose up -d …` (e.g. `docs/whatsapp-and-telegram.md:58`). On the VPS that
  should be the `hq` alias with the prod override, or Caddy and backup show up as orphans.

---

## Real `.env` (dev machine), checked without printing values
- `APP_ENV` = the example value (development).
- `ALLOWED_ORIGINS` = the example value (localhost).
- `HQ_DOMAIN` is **missing**, so the prod compose would refuse to start (`:?`). This is expected for a dev
  `.env`.
- `SESSION_SECRET`: set, 32+ characters, not the example.
- `POSTGRES_PASSWORD`: set, not the example.
- `ANTHROPIC_API_KEY`: set, not the placeholder.
- `DATABASE_URL` and `REDIS_URL` point to localhost. That is fine for dev; compose overrides them.
- Many optional keys are absent and fall back to the `config.py` defaults.
- For the VPS, create a fresh `.env` from `.env.example` as described in `DEPLOY.md` §4. Do not copy this one
  over.

## What's already right (verified)
- **Ports:** Postgres, Redis, API and web are published only on `127.0.0.1` (`docker-compose.yml:49-50,64-65,74-75,95-96`).
  Only Caddy publishes 80/443 (`docker-compose.prod.yml:19-22`).
- **Caddy:** automatic HTTPS with the HTTP-to-HTTPS redirect. HSTS 1 year, `-Server`, 25 MB body cap, SSE
  flushing on `/api` (`Caddyfile:6-27`).
- **Cookies:** httpOnly + SameSite=Lax + Secure in production (`api/auth.py:46-47`). Origin-check CSRF
  (`main.py:109-111`).
- **No reload, no debug:** uvicorn without `--reload`. Non-root containers (`backend/Dockerfile:31-32`,
  `frontend/Dockerfile:19,23`). Log rotation 5 × 10 MB.
- **Defaults:** `AUTO_APPROVE_HIRES=False` (`config.py:39`, `.env.example:41`). `MAX_USERS=4` enforced
  (`services/auth.py:91`, `api/users.py:64`). Budget default $90 (`config.py:37`). Limits 15/25/3/10
  (`config.py:40-43`).
- **Secrets stay out of the CLI and the web app:** the CLI subprocess env is an allowlist with no API keys
  (`llm/cli_backend.py:48-55,289-293`). The web container gets no `env_file` (`docker-compose.yml:85-96`).
  `frontend/.dockerignore` excludes `.env*`. The root `.dockerignore` excludes `.env`, `data`, `backups` and
  `.venv`.
- **Next.js:** `poweredByHeader: false`. `output: standalone`. `API_INTERNAL_URL` is baked through a build arg
  (`frontend/Dockerfile:10-11`, `docker-compose.yml:88-89`). No `NEXT_PUBLIC_*` variables.
- **Timezone:** IST comes from `TIMEZONE` everywhere through `ZoneInfo` (scheduler, budget, gateway, reports).
  `tzdata` is in the requirements. The backup container has `TZ=Asia/Kolkata`.
- **CLI volume:** `/data/cli` is created and `chown`ed to uid 1000 in the image, so a new named volume inherits
  that owner. It is not included in backups, which keeps the logins out of backup files.
- **Placeholder key:** `ANTHROPIC_API_KEY` is rejected at call time (`gateway.py:78`).

---

## Env var table

| Variable | Used in code | In .env.example | Notes |
|---|---|---|---|
| APP_ENV | ✅ config.py:21 | ✅ :6 | Prod override should force `production` (M2) |
| APP_VERSION | ✅ health.py:128, obs.py:35 | ❌ | Build arg `docker-compose.yml:16`; `update.sh` sets it |
| HQ_DOMAIN | ✅ prod compose:18, Caddyfile:5 | ✅ :8 | Missing in dev `.env` (expected) |
| SESSION_SECRET | ✅ config.py:159-165, telegram.py:92 | ✅ :10 | Example "change-me" is refused in prod (length < 32) |
| SESSION_DAYS | ✅ auth.py:46 | ❌ | Default 14 (L9) |
| ALLOWED_ORIGINS | ✅ main.py:110 (via `origins`) | ✅ :12 | Not derived from HQ_DOMAIN (L4) |
| MAX_USERS | ✅ services/auth.py:91 | ✅ :13 | No comment of its own |
| POSTGRES_PASSWORD | ✅ compose :22,:46, prod :37 | ✅ :16 | No example-value guard (M5) |
| DATABASE_URL | ✅ db/session.py:32, alembic/env.py:38 | ✅ :17 | Compose overrides it |
| REDIS_URL | ✅ services/redis.py:18, queue.py:37, worker.py:45 | ✅ :18 | Compose overrides it |
| LLM_BACKEND | ✅ | ✅ :24 | |
| ANTHROPIC_API_KEY | ✅ gateway.py:77 | ✅ :25 | Placeholder rejected |
| MODEL_CHIEF / WORKER / CHEAP | ✅ | ✅ :26-28 | |
| MONTHLY_BUDGET_USD | ✅ | ✅ :29 | |
| LLM_EFFORT / LLM_MAX_TOKENS | ✅ | ✅ :31-32 | |
| CODEX_MODEL_CHIEF / WORKER / CHEAP | ✅ | ✅ :34-36 | |
| CLI_MAX_CONCURRENT | ✅ cli_backend.py | ✅ :38 | |
| CLAUDE_CLI_PATH / CODEX_CLI_PATH | ✅ | ❌ | The error message tells users to set them (L9) |
| WEB_HELPER_MODEL | ✅ | ❌ | L9 |
| AUTO_APPROVE_HIRES | ✅ | ✅ :41 | Default false ✅ |
| MAX_AGENTS / MAX_TOOL_STEPS / MAX_HIERARCHY_DEPTH / MAX_RUN_MINUTES | ✅ | ✅ :42-45 | |
| MAX_RUNS_PER_HOUR | ✅ | ✅ :47 | |
| RUN_MODE | ✅ | ✅ :49 | Compose forces `worker` |
| SCHEDULER_ENABLED | ✅ main.py:87 | ❌ | Dev/test toggle (L9) |
| WHATSAPP_WEBHOOK_URL / _TOKEN | ✅ | ✅ :54-55 | |
| WHATSAPP_INBOUND_TOKEN | ✅ | ✅ :57 | |
| WHATSAPP_CLOUD_TOKEN / PHONE_NUMBER_ID / VERIFY_TOKEN / APP_SECRET / GRAPH_VERSION | ✅ | ✅ :59-63 | Verify token sits in a logged query string (L1) |
| WHATSAPP_TEMPLATE_NAME / _LANG | ✅ | ✅ :65-66 | |
| TELEGRAM_BOT_TOKEN | ✅ main.py:89, telegram.py:71,335 | ✅ :69 | **Logged by httpx (H1)** |
| VOICE_TRANSCRIPTION / VOICE_MODEL | ✅ | ✅ :71-72 | |
| SLACK_BOT_TOKEN / SLACK_APP_TOKEN | ✅ | ✅ :74-75 | |
| DISCORD_BOT_TOKEN | ✅ | ✅ :77 | |
| SMTP_HOST / PORT / USER / PASSWORD / FROM / STARTTLS | ✅ | ✅ :79-84 | |
| LINKEDIN_WEBHOOK_URL | ✅ | ✅ :86 | |
| ROUTINE_FIRE_URL / ROUTINE_FIRE_TOKEN | ✅ | ✅ :91-92 | |
| COMPANY_TAGLINE / ADDRESS / PHONE / EMAIL / WEBSITE | ✅ export.py | ✅ :95-99 | |
| COMPANY_NAME | ✅ | ✅ :101 | |
| TIMEZONE | ✅ scheduler.py:60 + 7 more | ✅ :102 | |
| EMBEDDINGS | ✅ | ✅ :105 | |
| FILES_DIR | ✅ | ✅ :108 | Compose overrides it to /data/files |
| MAX_UPLOAD_MB | ✅ | ✅ :109 | Caddy cap of 25 MB must stay above it |
| CONFIG_DIR | ✅ config.py:147 | ❌ | Internal; auto-detected |
| BACKUP_KEEP_DAYS | ✅ prod compose:39, backup.sh:7 | ✅ :112 | |
| RUN_MAX_ATTEMPTS / RUN_RETRY_MINUTES | ✅ | ✅ :115-116 | |
| QUALITY_AUTO_DELAY_S | ✅ | ✅ :117 | |
| OTEL_EXPORTER_OTLP_ENDPOINT | ✅ obs.py:27 | ✅ :121 | Exporter reads os.environ only (L10c) |
| OTEL_EXPORTER_OTLP_HEADERS | ✅ (read by the exporter itself) | ✅ commented out :122 | |
| OTEL_SERVICE_NAME | ✅ obs.py:34 | ✅ :123 | |
| `<CLIENT>_ANTHROPIC_API_KEY` (dynamic) | ✅ gateway.py:72 via `env_value` | n/a | Named per company in Settings; documented in docs/companies.md |
| MCP `${VAR}` refs (dynamic) | ✅ mcp.py:69-77 | n/a | Can reference any secret (M3) |
| API_INTERNAL_URL (frontend build) | ✅ next.config.ts:4 | ❌ | Build arg in compose / Dockerfile; fine |
| NEXT_DIST_DIR (frontend) | ✅ next.config.ts:9 | ❌ | E2E only; fine |
| CLAUDE_CONFIG_DIR / CODEX_HOME / HOME | ✅ backend/Dockerfile:25 | ❌ | Image env, not app settings |

Every key in `.env.example` is read either by `Settings`, by compose / Caddy (`HQ_DOMAIN`, `POSTGRES_PASSWORD`,
`BACKUP_KEEP_DAYS`) or by the OTel exporter. No dead keys were found.
