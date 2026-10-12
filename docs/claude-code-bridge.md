# Claude Code bridge — set-up guide

**What it does:** the **Tech Lead** agent can hand well-specified coding work to Claude Code. It calls
`delegate_to_claude_code(task_id, instructions)`. The request waits in **Approvals**, and nothing runs until you
approve it. Once approved, LA Agent HQ fires a **routine** on *your own* claude.ai account. The routine starts a
Claude Code cloud session that works in your GitHub repo. A **"Claude Code session" link** then appears on the
task, and a comment is added to it.

> Routines and their API trigger are a **research preview** (the trigger endpoint is marked *experimental*).
> Behaviour and limits may change. Source docs: <https://code.claude.com/docs/en/routines> and
> <https://platform.claude.com/docs/en/api/claude-code/routines-fire> (checked 2026-10-12).

## Before you start

- A claude.ai **Pro, Max, Team or Enterprise** plan with **Claude Code on the web** enabled. On Team/Enterprise,
  an Owner must not have turned routines off (claude.ai/admin-settings/claude-code).
- The **GitHub repository** the work should happen in, connected to Claude Code on the web.
- **Billing is your claude.ai subscription usage**, not the Anthropic API key or LA Agent HQ's monthly budget.
  The Budget page does not include these sessions.

## Step 1: Create the routine

1. Open **<https://claude.ai/code/routines>** and create a new routine.
2. Select the **GitHub repository** (or repositories) it may work in. Keep the **Default** cloud environment
   unless you need something else. Claude pushes its work to branches starting with `claude/`.
3. Write the routine's **prompt**. The text LA Agent HQ sends arrives in a block called `routine-fire-payload`,
   which Claude treats as untrusted, so your prompt has to tell Claude to use it. A good starting prompt:

   ```text
   You are working for Lets Automation. The task brief from our Tech Lead agent is in the
   routine-fire-payload block. Implement exactly what it asks in this repository:
   - Work on a new branch, keep changes focused, follow the repo's existing conventions.
   - Add or update tests for what you change and run the test suite.
   - Open a pull request whose description restates the task number, what changed, and how it was verified.
   If the brief is ambiguous or would need secrets or production access, stop and explain in the PR/session instead.
   ```

4. **Save** the routine. The trigger URL and token only exist after the routine is saved.

## Step 2: Add the API trigger and token

1. On the routines page, open your routine. Use the menu next to its name, then **Edit**.
2. Under **Select a trigger**, click **Add another trigger** and choose **API**.
3. The modal shows the trigger **URL**, which looks like
   `https://api.anthropic.com/v1/claude_code/routines/trig_01…/fire`.
4. Click **Generate token**. The token starts with `sk-ant-oat01-`. **It is shown only once**, so copy it now.
   To rotate it later, return to this modal and click **Regenerate**; that revokes the old token. Click
   **Revoke** to disable it.

The token can **only fire this one routine** and has no read access. LA Agent HQ never uses it for anything else.
All AI calls the agents make still go through `ANTHROPIC_API_KEY`.

## Step 3: Put them in `.env` and restart

```bash
ROUTINE_FIRE_URL=https://api.anthropic.com/v1/claude_code/routines/trig_01XXXXXXXXXXXXXXXXXXXXXX/fire
ROUTINE_FIRE_TOKEN=sk-ant-oat01-...
```

```bash
docker compose up -d        # api + worker pick up the new settings
```

Check **Settings → System**: *Claude code routine* should say **Connected**.

## Step 4: Use it

1. Give the **Tech Lead** a task, for example "Add CSV export to the la-crm leads page". You can create it on
   the Tasks page, or let the Chief delegate it.
2. The Tech Lead writes a self-contained brief (repository/area, goal, constraints, acceptance criteria, how to
   verify) and calls `delegate_to_claude_code`.
3. Open **Approvals**. You'll see **Start Claude Code session** with the full brief. **Edit** the brief if
   needed, then **Approve**.
4. The task gets a **Claude Code session** link: open it to watch the run on claude.ai. The Tech Lead is told the
   outcome in its inbox.

## What is sent

`POST <ROUTINE_FIRE_URL>` with these headers:
- `Authorization: Bearer <ROUTINE_FIRE_TOKEN>`
- `anthropic-version: 2023-06-01`
- `anthropic-beta: experimental-cc-routine-2026-04-01`

The body is `{"text": "Lets Automation task #<id>: <title>\n\n<brief>"}`, at most 65,536 characters. The
response carries `claude_code_session_url`, which is saved on the task.

## Limits and troubleshooting

| Problem | Cause / fix |
|---|---|
| "The Claude Code bridge isn't set up" | `ROUTINE_FIRE_URL` / `ROUTINE_FIRE_TOKEN` missing: do steps 2–3. |
| "the routine token was rejected" (401) | The token was regenerated or revoked: generate a new one, update `.env`, restart. |
| "the routine doesn't exist" (404) | Wrong URL: copy it again from the API trigger modal. |
| 400 | The routine is **paused**, or the brief is over 65,536 characters. |
| "hourly routine limit was reached" (429) | 30 runs/hour per routine (shared with *Run now*), 100 API fires/hour per account. |
| "Routines are disabled by your organization's policy" | A Team/Enterprise Owner turned routines off. |

- **One approval = one session.** The endpoint has no idempotency key; LA Agent HQ fires once per approval and an
  approval can only be decided once. Don't re-approve copies of the same request.
- Sessions run **without permission prompts** in the cloud and can push branches. That's why every fire waits
  for your approval.
- LA Agent HQ does not poll the session. Its status lives on claude.ai (the link) and in the PR it opens.
