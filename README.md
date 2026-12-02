# LA Agent HQ

**An AI team that works for Lets Automation around the clock, and asks you before anything leaves the company.**

LA Agent HQ is a private AI office for **Lets Automation** (Surat). You talk to one agent, the **Chief**, the way
you would in ChatGPT. The Chief runs a team of specialist agents: it plans the work, hands out tasks, hires new
agents when a skill is missing, checks the results and reports back to you. The team keeps working on its own
schedule, morning to night. You stay the Board: every hire and every outside action waits for your yes.

![Today page: what needs you, the ask box and a hire proposal waiting for approval](docs/images/today.png)

## How it works

```mermaid
flowchart TD
    You(["You, the Board"]) -->|"ask in chat, WhatsApp, Telegram, Slack or Discord"| Chief["Chief agent<br/>plans the work"]
    Chief -->|"splits into tasks"| Team["Specialist agents"]
    Chief -->|"nobody fits"| Hire["Hire proposal"]
    Hire -->|"you approve"| Team
    Team -->|"read-only work runs freely"| Tools["Web research, knowledge base,<br/>leads, documents"]
    Team -->|"anything going outside"| Approvals{"Approvals"}
    Approvals -->|"you approve"| World["WhatsApp, email, LinkedIn,<br/>code, spending"]
    Team -->|"results"| Results["Deliverables"]
    Results -->|"checked and summed up"| Chief
    Chief -->|"report, questions, next steps"| You
```

1. **You ask.** Type a request in the app, or message the Chief from WhatsApp, Telegram, Slack or Discord.
   Example: "Find 10 textile companies in Surat that could use WhatsApp automation."
2. **The Chief plans.** Small questions it answers itself. Bigger jobs become tasks for the right specialist.
   A job that needs several people becomes a **mission**: steps run in parallel where they can, and each step gets
   the results it depends on.
3. **The team grows when needed.** If no agent has the right skill, the Chief proposes a new hire (name, role,
   model, tools, schedule, budget). You approve, edit or reject it. Nobody joins without you.
4. **Agents do the work.** They search the web, read your company knowledge, save leads, draft messages and write
   documents, slides and reports. Reading and research run freely.
5. **Outside actions stop at Approvals.** Sending a WhatsApp or email, posting on LinkedIn, pushing code or
   spending money waits for your click. You can edit the text before you approve.
6. **Results come back.** Deliverables land on the task, the Chief reviews them, and you see them on **Today**.
   Your feedback becomes lessons the agents remember next time.

## Your starter team

| Agent | What it does | When it works on its own |
|---|---|---|
| **Chief** | Runs the team for you: plans, delegates, hires, reviews, reports | Checks in every 2 hours (9:00–21:00), Board brief at 21:00 |
| **Research Analyst** | Competitor, market and technology reports with sources | When asked |
| **Lead Hunter** | Finds and scores Gujarat businesses that fit, saves them as leads | Morning lead hunt at 7:00 |
| **Sales Writer** | Follow-ups in English, Gujarati or Hindi, and proposals | Daily follow-ups at 9:30 |
| **Content Marketer** | LinkedIn and Instagram posts, carousel scripts | Mon, Wed, Fri at 10:00 |
| **Tech Lead** | Specs, architecture notes and estimates; sends coding work to Claude Code | When asked |
| **Ops Reporter** | Sums up the day's work, results and costs | Daily summary at 20:30 |

The Chief can hire more, up to 15 agents in 3 levels.

![Agents page: each agent's live state, what it is doing now and its budget](docs/images/agents.png)

## Always working, never wasteful

- **Heartbeats:** each agent wakes on its schedule. It only uses AI when something is waiting (a message, a task or
  a due duty); otherwise it goes back to sleep at no cost.
- **Duties and routines:** fixed jobs at fixed times, such as the morning lead hunt or the evening report.
- **Watchers:** keep an eye on a public web page or RSS feed and alert you, or hand a task to an agent, when it
  changes. Checking costs nothing; only the follow-up work uses AI.
- **Self-healing:** a failed run retries by itself, and work cut off by a restart is retried or clearly marked so
  you can run it again.
- **Today page:** one screen with what needs you, who is working, what runs later today and what was delivered.

## You stay in control

- **Board approval** for every new hire and every outside action. Read-only tools never need approval.
- **Budgets:** every AI call is priced and logged per agent, per person and per model. A company limit and a limit
  per agent stop the work when the money for the month is used up.
- **Kill switch:** pause one agent or the whole company at once.
- **Limits:** at most 15 agents, 3 levels, 25 tool steps and 10 minutes per run, and a cap on runs per hour.
- **Privacy:** chats are private to each person. Lead research uses public business information only: no personal
  data, no logins or captchas bypassed, robots.txt respected.
- **Keys stay secret:** passwords and API keys live only in the server's settings file, never in the code. Client
  companies always run on their own API key.
- **Internal only:** the founder and up to 3 staff. There is no public sign-up.

## What's inside

- **Chat** with the Chief or any agent; attach PDF, Word, Excel, CSV, text or images.
- **Tasks board** with deliverables (documents, slides, reports), reviews and exports with the company letterhead.
- **Knowledge and memory:** company documents with search in any language, notes, and lessons learned.
- **Leads and outreach:** a lead pipeline from "new" to "won", with WhatsApp and email drafts that wait for approval.
- **Chat channels:** WhatsApp (two-way, with follow-ups), Telegram (voice notes too), Slack and Discord.
- **Connected apps:** Gmail, Calendar, Drive, Docs and Sheets through "Sign in with Google", plus other apps (MCP).
- **Skills and quality checks:** reusable skills for agents and automatic checks of their work.
- **Companies:** run separate client companies from templates, each with its own team, data and API key.
- **Activity, alerts and budget pages** to see every run, every problem and everything spent.

## Choose the AI engine

| Engine | Runs on | Cost |
|---|---|---|
| **Claude API key** | An Anthropic API key | Pay per use, shown on the Budget page |
| **Claude plan** | Your Claude Pro or Max subscription | Included in the plan, within its usage limits |
| **ChatGPT plan** | Your ChatGPT subscription (Codex) | Included in the plan, within its usage limits |

Switch any time in **Settings → AI engine**. Chats, tasks and schedules all move to the new engine at once.

## Under the hood

```mermaid
flowchart LR
    Web["Web app<br/>Next.js"] --> API["API<br/>FastAPI"]
    Channels["WhatsApp, Telegram,<br/>Slack, Discord"] --> API
    API --> DB[("Postgres<br/>+ pgvector")]
    API --> Queue[("Redis")]
    Queue --> Worker["Worker<br/>agent runs + scheduler"]
    Worker --> DB
    API --> Gateway["AI gateway<br/>budget check + cost log"]
    Worker --> Gateway
    Gateway --> Engines["Claude API, Claude plan<br/>or ChatGPT plan"]
```

- **Backend:** Python, FastAPI, SQLAlchemy, Alembic migrations, arq worker.
- **Frontend:** Next.js 16 and React, light and dark themes, works on phones.
- **Data:** PostgreSQL with pgvector for knowledge search (a local multilingual model, no data sent out), Redis
  for the job queue and live updates.
- **AI:** one gateway for every model call: checks budgets, logs tokens and cost, and gives plain-language errors.
- **Runs anywhere Docker runs:** a laptop for testing, a VPS in production with HTTPS and nightly backups.

## Documentation

| Guide | What's in it |
|---|---|
| [Set up and run](docs/run-without-claude-subscription.md) | Every step and command, from installing Docker to the first chat |
| [AI engines and sign-in](docs/subscription-login.md) | Claude plan, ChatGPT plan, API key, usage limits |
| [Server deployment](docs/DEPLOY.md) | VPS, HTTPS, backups, updates and rollback |
| [Missions](docs/missions.md) | One request, the whole team, one answer |
| [Client companies](docs/companies.md) | Separate companies from templates, each on its own key |
| [WhatsApp and Telegram](docs/whatsapp-and-telegram.md) | Two-way WhatsApp, follow-ups, Telegram and other channels |
| [Apps, skills and quality](docs/apps-skills-quality.md) | Connected apps, Google sign-in, skills, quality checks |
| [Claude Code bridge](docs/claude-code-bridge.md) | Sending coding work to Claude Code |
| [Product spec](docs/BUILD_PROMPT.md) | The original specification |
| [Launch audit](docs/LAUNCH_AUDIT.md) | The pre-launch review and its fixes |
| [For developers](docs/agents/architecture.md) | Architecture map, testing and project rules (start with [CLAUDE.md](CLAUDE.md)) |
