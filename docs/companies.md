# Companies (multi-company) and templates

One LA Agent HQ can run several separate **AI offices**, for example one for Lets Automation and one per client.

## What "separate" means

Each company has its own:
- agents, org chart and skills
- chats, tasks, goals, routines and approvals
- leads, knowledge, memory, alerts and connected apps
- budget and AI usage

Nothing is shared between companies. Agents only see their own company's team, data and tools, and the Activity
feed only shows the company you have open.

Your team (the admin and up to 3 staff) uses one login and switches companies from the box at the top of the
sidebar, which appears once there are two or more. There is still no public sign-up.

## AI keys: every client brings their own

- **Your own company** (the first one, marked "Yours") uses `ANTHROPIC_API_KEY`, or your Claude or ChatGPT
  subscription (Settings → AI engine).
- **Every other company** runs only on **its own Anthropic API key** and is billed to that key. It never uses your key
  or your subscriptions. The subscriptions are for your own use, and the original spec requires this.
  1. Get the client's key (`sk-ant-api…`) from their own console.anthropic.com account.
  2. Add it to `.env` under the variable name shown for that company, e.g. `KIRAN_GEMS_ANTHROPIC_API_KEY=sk-ant-api…`.
  3. Run `docker compose up -d api worker`.

  Until the key is set, that company's agents say so instead of answering.

WhatsApp, Telegram and the Claude Code bridge are configured in `.env` for your own company. The Telegram bot still
notifies you about client companies' approvals and alerts, labelled `[Client name]`, and its ✅/❌ buttons work for
them too.

## Create a company

**Settings → Companies → New company** and choose how to start:
- **The starter team**: Chief plus 6 specialists, like your own first setup.
- **Just a Chief**: it proposes hires as work comes in.
- **A template file**: a team exported from another company.

## Templates

**Template** next to any company downloads its *team setup* as a JSON file:
- agents (instructions, model tier, tools, schedules, duties, reporting lines)
- skills
- routines (without their secret trigger URLs)
- quality checks
- connected apps (only `${ENV}` references)
- company notes

Templates contain **no data and no secrets**: no leads, chats, tasks, files or keys. Use them to set up a new client
in seconds, or to keep a copy of a team design. Tools that don't exist on the target install are left out, and you're
told which ones.

## Delete a company

The bin icon deletes a client company and **all of its data**. It can't be undone, and you must type the company's
name to confirm. Your own company can't be deleted. Uploaded files stay on disk in `FILES_DIR`.
