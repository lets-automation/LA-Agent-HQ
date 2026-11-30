# Run the agents on your Claude or ChatGPT subscription

LA Agent HQ can run every model call on one of three engines. You choose one in **Settings → AI engine**
(admins only):

| Engine | Uses | Billing |
|---|---|---|
| **Claude plan** | the official Claude Code CLI, signed in to your Claude Pro/Max account | your plan's usage limits |
| **ChatGPT plan** | the official OpenAI Codex CLI, signed in to your ChatGPT account | your plan's usage limits |
| **Claude API key** | `ANTHROPIC_API_KEY` in `.env` | pay per token, shown on the Budget page |

This works the same way as the official VS Code extensions. The app drives the official CLI, and the CLI keeps
the login on the `cli` Docker volume, which the api and worker containers share. The app never sees your password
and never stores tokens. The CLI runs with no API keys and no app secrets in its environment.

## Connect from the browser

**Settings → AI engine → Claude plan → Connect**
1. Click **Open claude.ai** and sign in. If you're already signed in, just approve.
2. claude.ai shows an authentication code. Paste it into the box and click **Connect**.
   The code is passed straight to the CLI and is never stored.

**Settings → AI engine → ChatGPT plan → Connect**
1. Copy the code shown in the dialog.
2. Click **Open ChatGPT sign-in**, enter the code and approve. The dialog finishes by itself.
   If ChatGPT says device sign-in is disabled, turn on device code login for Codex in your ChatGPT security
   settings and try again.

Then click **Use for agents** on the engine you want. Chats, delegated tasks, heartbeats, duties, titles and
lessons all switch at once. **Disconnect** signs the CLI out. If that engine was active, agents fall back to the
API key.

## What you see once connected

- **Account and plan**: e.g. "Connected as you@… · Claude Pro" or "· plus".
- **Plan usage**: the 5-hour and weekly windows, with % used and the time each one resets.
  - ChatGPT: read live from your account.
  - Claude: updates after every agent reply. **Check now** makes one tiny call to refresh it.
  - Bars turn amber at 75% and red at 90%.
- **Models**: the models your plan offers, plus the ones it doesn't offer (e.g. Opus on Pro). Pick a model for each
  agent tier:
  - **Chief & managers**: agents on the chief tier (Opus/Fable).
  - **Workers**: worker-tier agents (Sonnet).
  - **Quick tasks**: chat titles, lessons and cheap-tier agents (Haiku).

  "Agent's own" (Claude) passes each agent's stored model as is. "Codex default" uses Codex's default for your plan.

## Terminal fallback

If browser sign-in isn't possible, these commands do the same thing:

```bash
docker compose exec -it api env -u ANTHROPIC_API_KEY claude auth login
docker compose exec -it api codex login --device-auth
```

`.env` `LLM_BACKEND` (`api` | `claude-cli` | `codex-cli`) is only the default. The choice in Settings wins.

## How a call works

- Each model call runs the CLI headless (`claude -p` or `codex exec`) in an empty temporary folder:
  - **Claude:** built-in coding tools are off. Only WebSearch and WebFetch are on, for agents that have `web_search`.
  - **Codex:** runs in a read-only sandbox.
- Company tools (tasks, leads, memory, hiring…) still run inside the app, with the same input checks and **Board
  approvals**. The model asks for a tool with a `<tool_call>` block, and the app runs it and sends back the result.
- Usage is logged per agent with token counts and **$0 cost**, because your plan pays for it.
- At most `CLI_MAX_CONCURRENT` CLI calls (default 2) run at once in each container.

## Limits to know

- Each step starts the CLI again, so it is a few seconds slower than the API.
- Codex has no web search in this setup.
- A subscription belongs to one person, so keep the provider's terms in mind before letting staff run heavy work
  on your plan. Busy heartbeat schedules use up the plan's limits faster.
