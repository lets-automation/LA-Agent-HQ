# Deploy LA Agent HQ on a fresh Ubuntu server (about 25 minutes)

You'll end up with **https://hq.yourdomain.com** running the full stack:
- Caddy with automatic HTTPS
- the Next.js web app
- the FastAPI API
- the agent worker
- Postgres with pgvector
- Redis
- nightly backups

Each command block is copy-paste.

## 0. What you need (5 min)

- A VPS with **Ubuntu 24.04**, **2 vCPU / 4 GB RAM / 40 GB disk** or more (DigitalOcean, Hetzner, AWS Lightsail…).
- A domain you control. Create a DNS **A record** `hq.yourdomain.com` → the server's public IP **now**, so it
  has propagated by step 5.
- Your **Anthropic API key** (console.anthropic.com → API keys).
- Access to this repository from the server: a GitHub deploy key, or an HTTPS token for a private repo.

## 1. Log in, update, firewall (3 min)

```bash
ssh root@YOUR_SERVER_IP
apt update && apt -y upgrade
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp && ufw --force enable
timedatectl set-timezone Asia/Kolkata
```

## 2. Install Docker (2 min)

```bash
curl -fsSL https://get.docker.com | sh
docker --version && docker compose version     # Compose v2.24+ expected
```

## 3. Get the code (1 min)

```bash
git clone <YOUR-REPO-URL> /opt/la-agent-hq
cd /opt/la-agent-hq
```

## 4. Configure `.env` (5 min)

```bash
cp .env.example .env
openssl rand -base64 48 | tr -d '\n'; echo   # -> SESSION_SECRET
openssl rand -hex 24                          # -> POSTGRES_PASSWORD
nano .env
```

Set at least these values (leave everything else at its default for now):

| Key | Value |
|---|---|
| `APP_ENV` | `production` (secure cookies; refuses to start without a real `SESSION_SECRET`) |
| `SESSION_SECRET` | the first random string |
| `HQ_DOMAIN` | `hq.yourdomain.com` |
| `ALLOWED_ORIGINS` | `https://hq.yourdomain.com` |
| `POSTGRES_PASSWORD` | the second random string (Docker builds `DATABASE_URL` from it; you can ignore `DATABASE_URL`) |
| `ANTHROPIC_API_KEY` | your key |
| `MONTHLY_BUDGET_USD` | your AI spend cap, e.g. `90` (also editable later in the Budget page) |

Integrations are all optional and can be added later: WhatsApp webhook, SMTP, LinkedIn webhook, and the Claude
Code bridge (see [docs/claude-code-bridge.md](docs/claude-code-bridge.md)). `.env` is never committed. Keep a
copy in your password manager.

## 5. Start everything (6–8 min, mostly the first build)

```bash
alias hq='docker compose -f docker-compose.yml -f docker-compose.prod.yml'
echo "alias hq='docker compose -f docker-compose.yml -f docker-compose.prod.yml'" >> ~/.bashrc
APP_VERSION=$(git rev-parse --short HEAD) hq up -d --build
hq ps            # all services "running"; api/postgres/redis "healthy"
```

The API applies database migrations on start. Caddy fetches the HTTPS certificate on the first visit; if DNS
isn't pointing at the server yet, it keeps retrying.

## 6. Create your admin account (1 min)

```bash
hq exec api python /app/scripts/create_user.py add --name "Your Name" --email you@yourdomain.com --role admin
```

You'll be asked for a password (10+ characters). Add up to 3 staff later in **Settings → People**.

## 7. Check it (2 min)

1. Open **https://hq.yourdomain.com** and sign in.
2. **Settings → System health**: Database, Redis and Heartbeats should be green. Backups show "No backup
   recorded yet" until the first night; run one now if you like:
   ```bash
   hq exec backup bash /scripts/backup.sh
   ```
3. Say hello to the Chief in the chat. The answer streams in, and the cost appears on the **Budget** page.

## 8. Teach it about your company (optional, 2 min)

Upload pricing, services, case studies and SOPs on the **Knowledge** page. Or put the files into `knowledge/`
on the server and run:

```bash
hq exec api python /app/scripts/ingest_knowledge.py
```

The first indexing run downloads the multilingual embedding model (~120 MB, once).

---

## Daily operations

| What | Command |
|---|---|
| See status | `hq ps` |
| Logs (live) | `hq logs -f --tail=100 api worker` |
| Restart one service | `hq restart worker` |
| Stop everything now | **Settings → Kill switch** (keeps the site up), or `hq stop` |
| Manual backup | `hq exec backup bash /scripts/backup.sh` |
| Disk usage | `df -h /` and `du -sh /opt/la-agent-hq/backups` |

**Logs** rotate automatically: at most 5 × 10 MB per container.

**Backups** run every night at 02:00 IST into `/opt/la-agent-hq/backups/`. Each run produces `hq-*.dump` for the
database and `files-*.tar.gz` for uploads, knowledge files and deliverables. Both are kept for 14 days
(`BACKUP_KEEP_DAYS`). The health dashboard turns red if the last backup is older than 30 hours. **Copy backups
off the server** too, e.g. a nightly `rclone copy /opt/la-agent-hq/backups remote:la-agent-hq` cron job.

**Restore** a backup. This replaces the current data and asks for confirmation:

```bash
scripts/restore.sh backups/hq-20261012-0200.dump backups/files-20261012-0200.tar.gz
```

## Update

```bash
cd /opt/la-agent-hq && scripts/update.sh
```

The script:
1. takes a backup;
2. remembers the current code version and database schema revision;
3. pulls the new code, rebuilds, and migrates (on API start);
4. waits until the app is healthy.

## Roll back

```bash
cd /opt/la-agent-hq && scripts/rollback.sh
```

This puts the database schema back to the recorded revision, then the code back to the previous version. If the
data itself needs rewinding, restore the backup that `update.sh` made just before the update (newest
`backups/hq-*.dump`). When the problem is fixed: `git checkout main && scripts/update.sh`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Browser says the certificate is invalid / Caddy logs ACME errors | DNS A record not pointing at the server yet, or port 80/443 blocked. Check `dig +short hq.yourdomain.com`, `ufw status`, then `hq restart caddy`. |
| "Request blocked: unknown origin" | `ALLOWED_ORIGINS` must be exactly `https://hq.yourdomain.com`; `hq up -d` after editing `.env`. |
| Login works but you're logged out immediately | You're on `http://`; production cookies are HTTPS-only. Use the https URL. |
| `api` keeps restarting | `hq logs --tail=200 api`. Usually a wrong `POSTGRES_PASSWORD`/`SESSION_SECRET` in `.env`, or a failed migration (restore + roll back). |
| Agents never wake up | **Settings → System health → Heartbeats**. If stale: `hq logs --tail=100 worker`, `hq restart worker`. Also check the kill switch and the monthly budget. |
| "budget is used up" | Raise it on the Budget page (company) or the agent's profile (agent). |
| Out of disk | Old backups: lower `BACKUP_KEEP_DAYS` and copy them off the server; Docker build cache: `docker system prune -f`. |

## Security notes

- Only Caddy (ports 80/443) is exposed. Postgres, Redis, the API and the web app listen on `127.0.0.1` / the
  Docker network.
- HTTPS with HSTS, secure httpOnly session cookies, and an origin check on every state-changing request.
- Login is limited to 10 attempts per minute per IP, and the API is rate-limited per user and per IP.
- Users: the admin plus up to 3 staff (`MAX_USERS`). There is no public sign-up. Deactivating someone signs them
  out everywhere.
- Every external action (WhatsApp, email, posts, API writes, Claude Code) waits for an admin's approval.
- Keep the server patched: `apt update && apt -y upgrade` monthly, and run `scripts/update.sh` for app updates.
