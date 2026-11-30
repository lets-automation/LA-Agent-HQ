# Connected apps (MCP), Skills and Quality checks

## Connected apps (MCP)

**Settings → Connected apps (MCP)** gives agents tools from other apps (Google Sheets, Notion, a CRM, Zapier MCP,
your own server) over the Model Context Protocol.

1. Click **Add app** and choose how to reach the server:
   - **URL**, for hosted MCP servers (Streamable HTTP), e.g. `https://mcp.example.com/mcp`.
   - **Command**, for servers you run inside the backend container, e.g. `npx` with arguments
     `-y @some/mcp-server`. Node is already in the image.
2. **Tokens never go in the app.** Write a reference like `${SHEETS_TOKEN}` as the header or variable value, put
   `SHEETS_TOKEN=…` in `.env`, and run `docker compose up -d api worker`.
3. The app connects and lists the server's tools. Each tool gets a policy:
   - **Allowed**: the agent uses it directly. This is the default for tools the server marks read-only.
   - **Ask first**: the call goes to **Approvals** (and Telegram) with the exact arguments, and runs only if you
     approve it. This is the default for everything else.
   - **Off**: agents never see the tool.
4. Give an agent the app on its **Tools** tab by ticking `mcp:<short name>`. Removing the app takes it away from
   every agent.

Tools appear to agents as `mcp__<short name>__<tool>`. Results are cut at 20,000 characters. Click **Refresh** after
the server adds new tools.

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
