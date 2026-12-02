# Run LA Agent HQ without a Claude subscription

This guide takes you from zero to a working app on a Windows PC, step by step, with every command.
You don't need a Claude Pro/Max subscription. You need **one** of these instead:

| Way | What you need | What it costs | Good to know |
|---|---|---|---|
| **A. Claude API key** (recommended) | An account at console.anthropic.com with credits | Pay only for what the agents use | Every feature works, including web search. Cost shows on the Budget page. |
| **B. ChatGPT plan** | A ChatGPT plan that includes Codex (for example Plus or Pro) | Included in your plan, within its usage limits | No web search in this setup, so lead research is weaker. A bit slower. |
| **C. Demo only** | Nothing | Free | Pre-written test answers. Only for looking at the screens. |

Commands are for **PowerShell** (Start menu → type "PowerShell"). Copy one block at a time.

---

## Part 1: Install Docker Desktop (one time, about 15 minutes)

1. Download Docker Desktop for Windows from https://www.docker.com/products/docker-desktop/ and install it.
   Keep the "Use WSL 2" option ticked. Restart the PC if it asks.
2. Open Docker Desktop and wait until the bottom-left corner says the engine is running.
3. Optional, recommended: Docker Desktop → Settings → General → tick "Start Docker Desktop when you sign in".
   The app then starts by itself every time you turn on the PC.
4. Check it in PowerShell:

```powershell
docker --version
docker compose version
```

Both should print a version number. If you see "error during connect", Docker Desktop isn't open yet.

## Part 2: Get your Claude API key (way A only, about 5 minutes)

A Claude subscription and the API are billed separately. The API key is not part of any subscription.

1. Go to https://console.anthropic.com and sign up or log in.
2. Open **Settings → Billing** and add credits (prepaid, any amount you are comfortable with).
3. Open **API keys** → **Create key**. Give it a name like `la-agent-hq`.
4. Copy the key (it starts with `sk-ant-`). It is shown only once. Keep it private:
   never send it on WhatsApp or email, and never put it anywhere except the `.env` file below.

Using way B? Skip this part. You connect ChatGPT later, inside the app (Part 7).

## Part 3: Get the code and open the project folder

**Already have the folder on this PC?** Just open it:

```powershell
cd "D:\vs code\p work\la-agent-hq"
```

**New PC?** Install Git from https://git-scm.com/download/win (keep the default options), then download the
code from GitHub. If the repository is private, a GitHub sign-in window opens: sign in with an account that has
access to it.

```powershell
cd D:\
git clone https://github.com/lets-automation/LA-Agent-HQ.git la-agent-hq
cd la-agent-hq
```

To get the newest code later: `git pull`, then `docker compose up -d --build`.

## Part 4: Create and fill in the `.env` settings file

The `.env` file holds your passwords and keys. Git ignores it, so it is never uploaded.

**1. Create it (only if you don't have one yet; this command never overwrites an existing `.env`):**

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

**2. Make a random secret for logins.** Run this and copy the long text it prints:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

No Python on this PC? Docker can do it: `docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_urlsafe(48))"`

**3. Open the file:**

```powershell
notepad .env
```

**4. Change these lines, then save and close Notepad:**

| Line | What to put |
|---|---|
| `SESSION_SECRET=` | the long random text from step 2 |
| `POSTGRES_PASSWORD=` | a strong database password you make up (letters and numbers) |
| `DATABASE_URL=` | put the same database password in place of `change-me-db-password` (only used when running without Docker) |
| `LLM_BACKEND=` | `api` for way A, `codex-cli` for way B |
| `ANTHROPIC_API_KEY=` | your `sk-ant-...` key (way A). For way B, leave it as it is. |
| `MONTHLY_BUDGET_USD=` | the most the whole company may spend on AI per month, in dollars, e.g. `30` |
| `COMPANY_NAME=`, `TIMEZONE=` | already set for Lets Automation / India. Change if needed. |

Important:
- Keep each setting on one line. Don't add comments after a value.
- **If the app has already been started once, don't change `POSTGRES_PASSWORD`.** The database keeps its first
  password, and the app will fail to connect. Put the old one back if that happens.

## Part 5: Start the app

```powershell
docker compose up -d --build
```

The first time takes about 5–15 minutes (it builds everything). Later starts take seconds. Then check:

```powershell
docker compose ps
```

You should see 5 services: `api` (healthy), `web`, `worker`, `postgres` (healthy), `redis` (healthy).
If `api` is not healthy after 2 minutes, see **Problems and fixes** at the end.

Extra check (should print `{"status":"ok","db":true,"redis":true}`):

```powershell
curl.exe http://localhost:8100/api/health
```

## Part 6: Create your login (first time only)

Use PowerShell for this (Git Bash can't show the password prompt). Put in your own name and email:

```powershell
docker compose exec api python /app/scripts/create_user.py add --name "Founder" --email you@example.com --role admin
```

It asks for a password twice (at least 10 characters). Nothing shows while you type; that's normal.

Add up to 3 staff members later the same way, with `--role staff` (4 users in total).

## Part 7: Open the app and choose the AI engine

1. Open http://localhost:3000 and log in.
2. Go to **Settings → AI engine**.
   - **Way A (API key):** the "Claude API key" row should say "Key set in .env". If another engine shows as
     **Active**, click **Use for agents** on the Claude API key row.
   - **Way B (ChatGPT):** on **ChatGPT plan** click **Connect**, copy the code, click **Open ChatGPT sign-in**,
     enter the code and approve. The dialog finishes by itself. Then click **Use for agents**.
     If ChatGPT says device sign-in is disabled, turn on device code login for Codex in your ChatGPT security
     settings and try again. Terminal fallback: `docker compose exec -it api codex login --device-auth`

> The choice in **Settings → AI engine** wins over `LLM_BACKEND` in `.env`. If you used the Claude plan before
> and your subscription ended, agents keep trying the Claude plan until you click **Use for agents** on another
> engine.

## Part 8: First test

1. On the **Today** page, type in the chat box: `Hi Chief, introduce yourself in two lines.` and press Enter.
2. The Chief should answer within a few seconds.
3. Open **Budget**: way A shows the cost of that message (a few cents or less). Way B shows $0, because your plan pays.

Done. The app is running.

## Part 9: Keep costs under control (way A)

- **Company limit:** `MONTHLY_BUDGET_USD` in `.env` (or change it in Settings). When it is used up, agents stop and say so.
- **Per agent:** every agent has its own monthly budget on its profile page.
- **Cheaper models:** open an agent's page and change its **Model**. The Chief tier (Opus) costs the most,
  Workers (Sonnet) less, Quick (Haiku) very little. Prices the app uses, in dollars per million tokens
  (from `config/pricing.yaml`; check Anthropic's pricing page for the latest):

  | Model | Input | Output |
  |---|---|---|
  | claude-opus-5-5 (Chief) | 4.00 | 20.00 |
  | claude-sonnet-5-5 (Workers) | 2.00 | 10.00 |
  | claude-haiku-5-5 (Quick) | 0.10 | 0.50 |

- Heartbeats cost nothing when an agent has no work. Busy schedules (duties every hour) cost more.
- Approvals still protect you: nothing is sent, posted or paid without your click.

## Part 10: Everyday commands

| I want to… | Command |
|---|---|
| Start the app | `docker compose up -d` |
| Stop the app (data is kept) | `docker compose stop` |
| See if it's running | `docker compose ps` |
| See what it's doing / errors | `docker compose logs -f --tail 100 api worker` (Ctrl+C to leave) |
| Apply a change in `.env` | `docker compose up -d --force-recreate api worker` |
| Get the newest code and apply it | `git pull` then `docker compose up -d --build` |
| Add a staff login | `docker compose exec api python /app/scripts/create_user.py add --name "Name" --email name@example.com --role staff` |
| Reset someone's password | `docker compose exec api python /app/scripts/create_user.py reset --email name@example.com` |
| Turn off someone's login | `docker compose exec api python /app/scripts/create_user.py deactivate --email name@example.com` |
| Load the files in the `knowledge/` folder | `docker compose exec api python /app/scripts/ingest_knowledge.py` |

`docker compose restart` does **not** read a changed `.env`. Use the `--force-recreate` command above.

> **Never run `docker compose down -v`.** The `-v` deletes all data: chats, agents, tasks, leads, files and
> logins. Plain `docker compose down` is safe (it keeps the data).

## Way C: Demo only (no AI account, just to look around)

This runs the test version of the app: a fake Claude with pre-written answers and a temporary database
that starts empty every time. Nothing you do here is kept. It needs Python 3.11+ and Node.js 24 on the PC.

Window 1 (backend; the first two commands only the first time):

```powershell
cd "D:\vs code\p work\la-agent-hq\backend"
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt -c requirements.lock
.venv\Scripts\python -m tests.e2e_server 8101
```

Window 2 (website; `npm install` only the first time):

```powershell
cd "D:\vs code\p work\la-agent-hq\frontend"
npm install
$env:API_INTERNAL_URL = "http://127.0.0.1:8101"; npx next dev -p 3001
```

Open http://localhost:3001 (it must be port 3001). The demo login is at the top of `backend/tests/e2e_server.py`.
Only some messages get a sensible reply, for example the suggestion buttons on Today. Press Ctrl+C in both
windows to stop.

## Problems and fixes

| You see | Why | Fix |
|---|---|---|
| "error during connect" / "cannot find the file specified" | Docker Desktop isn't running | Open Docker Desktop, wait for "running", try again |
| `set POSTGRES_PASSWORD in .env` | `.env` missing or the line is empty | Do Part 4 |
| `api` never becomes healthy; logs say "password authentication failed" | `POSTGRES_PASSWORD` was changed after the first start | Put the first password back in `.env`, then `docker compose up -d --force-recreate api worker` |
| "ANTHROPIC_API_KEY is not set. Add it to .env and restart the app." | No key in `.env` | Add the key (Part 4), then `docker compose up -d --force-recreate api worker` |
| "The Anthropic API key was rejected" | Wrong or deleted key | Make a new key in the Console, put it in `.env`, recreate as above |
| "Your Anthropic account is out of API credits" | Credits used up | console.anthropic.com → Settings → Billing → add credits. No restart needed. |
| "This month's AI budget (...) is used up" | The app's own monthly limit | Raise it in Settings (or `MONTHLY_BUDGET_USD`), or wait for next month |
| "…'s monthly budget (...) is used up" | That agent's own limit | Raise it on the agent's profile page |
| Agents still try the Claude plan | Settings → AI engine still has Claude plan active | Click **Use for agents** on Claude API key or ChatGPT plan (Part 7) |
| "the input device is not a TTY" | Command run in Git Bash | Run it in PowerShell |
| http://localhost:3000 doesn't open | Another program uses port 3000, or the app is still starting | `docker compose ps`; wait a minute; close other dev servers on 3000 |
| Something else | | `docker compose logs --tail 200 api worker` and read the last red lines |

## More help

- [README.md](../README.md): what the app is and how it works.
- Developer commands (running without Docker, tests): the "Run" section of [CLAUDE.md](../CLAUDE.md) and
  [agents/testing.md](agents/testing.md).
- [subscription-login.md](subscription-login.md): the three AI engines in detail.
- [DEPLOY.md](DEPLOY.md): put it on a server (VPS) with HTTPS and nightly backups.
- [companies.md](companies.md): client companies. Each client company always uses its **own** API key.
