# Connected apps (MCP), Skills and Quality checks

## Connected apps (MCP)

**Settings → Plugins → Add app** gives agents tools from other apps (Gmail, Google Calendar/Drive/Docs/Sheets, Notion,
a CRM, Zapier MCP, your own server) over the Model Context Protocol.

1. **Add app.** Pick a popular Google app, or paste the app's MCP address (from its docs, usually ending in `/mcp`).
   The name fills itself in. Advanced: start a server inside the backend container with a command (e.g. `npx`).
2. **The app's page opens** (`Settings → Plugins → <app>`): status, what agents can do, the tools, who can use it.
3. **Sign in** if the app asks (all Google apps do): press **Sign in with Google**, approve on Google's screen, and you
   come back signed in. Agents then act as that account; the sign-in renews by itself. **Sign out** on the same page.
   Apps that take a fixed token instead: switch on "It needs an access token" when adding and put the token in `.env`
   (`GMAIL_TOKEN=…`); the app only stores the variable's name.
4. **Permissions per tool:** **Allow** (runs at once; default for read-only tools), **Ask me** (waits in Approvals and
   on Telegram with the exact arguments; default for anything that sends, changes or deletes), **Off** (hidden).
   "Allow all reads" / "Ask for all changes" set them in one go.
5. **Who can use it:** switch agents on in the app page (or tick `mcp:<short name>` on an agent's Tools tab).

Tools appear to agents as `mcp__<short name>__<tool>`. Results are cut at 20,000 characters. Click **Refresh** after
the server adds new tools.

### One-time setup for "Sign in with Google" (about 5 minutes)

Google doesn't let apps register themselves, so LA Agent HQ uses an OAuth client in **your** Google Cloud project:

1. Open [Google Cloud → APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials) (any project).
2. **OAuth consent screen:** type *External* (or *Internal* if you use Google Workspace), your app name, and add your
   own Google account under **Test users**.
3. **Create credentials → OAuth client ID → Web application.** Authorized redirect URI:
   `http://localhost:3000/api/mcp/oauth/callback` (on the server: `https://<HQ_DOMAIN>/api/mcp/oauth/callback`, and set
   `PUBLIC_URL=https://<HQ_DOMAIN>` in `.env`). The app page shows the exact URI with a copy button.
4. **Enable the API** for each app in the same project (Gmail API, Google Calendar API, Google Drive API, …).
5. In `.env`: `GOOGLE_OAUTH_CLIENT_ID=…` and `GOOGLE_OAUTH_CLIENT_SECRET=…`, then `docker compose up -d api worker`.

Good to know: while the consent screen is in *Testing*, Google ends the sign-in after 7 days, so you sign in again
weekly. *Internal* (Workspace) apps don't have that limit; publishing an *External* app with Gmail access needs
Google's verification.

**Where the sign-in is kept:** encrypted in the database (key: `APP_ENCRYPTION_KEY`, or derived from `SESSION_SECRET`),
never logged and never sent to the browser. Changing that key only means signing in again.

## Skills

**Skills** in the sidebar holds reusable instructions, for example "Gujarati WhatsApp follow-up", "Proposal
format" or "How we price chatbots".

- Tick the agents that should have a skill. Its current instructions are then added to that agent's context on every
  chat and run, and the change is saved in the agent's **History** tab.
- **Every save is a new version.** Add a note about what changed, and restore any older version with one click.
- **Test inputs and Try it:** save a few typical requests, then run them, either generically or as a specific
  agent, to see the output before agents use the new version. Each run uses your AI engine (up to 5 tests).
- **Archive** removes a skill from every agent's context without deleting its history.

## Feedback and quality checks

- **👍/👎 on any chat answer.**
  - 👎 asks what was wrong (optional) and turns it into a short lesson in that agent's memory (Memory tab,
    source "feedback").
  - 👍 with no comment costs nothing.
  - After a 👍 you can choose **Save as quality check**.
- **Agent → Quality tab:** saved test tasks with "what a good answer must do".
  - A check runs the agent for real (instructions, skills and memory) but with **read-only tools only**, so nothing
    is sent, saved or posted.
  - A judge model then scores the answer 0–10 (7 or more passes) and says what was missing.
  - The score history shows the agent's config version (`v3: 8 · v4: 5`), so you can see when an instruction change
    made things worse, and roll it back from the History tab.
