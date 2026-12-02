# Two-way WhatsApp, follow-ups, Telegram and routines

## WhatsApp: replies come back into the app

When a lead replies:

1. The message is saved on the lead (**Leads → click the company** opens the conversation).
2. The lead becomes **replied**, and its follow-up sequence stops.
3. The Sales Writer gets a high-priority task, **"Reply to <company> on WhatsApp"**, with the whole conversation.
   It drafts an answer, and the answer waits in **Approvals** (or on Telegram) for you.
4. You get an alert in the bell and on Telegram.

If someone you don't know writes in, they become a new lead.

### Option A: your existing WhatsApp tool (generic webhook)

Use this for your own WhatsApp agent, or for Interakt, WATI, AiSensy, Zapier or Make.

```
POST https://<your-domain>/api/integrations/whatsapp/inbound
Authorization: Bearer <WHATSAPP_INBOUND_TOKEN>
Content-Type: application/json

{"from": "+91 98250 12345", "message": "Yes, interested", "name": "Kiran Gems", "id": "provider-message-id"}
```

`id` is optional, but send it if you can: it stops retries from creating duplicates. Sending still uses
`WHATSAPP_WEBHOOK_URL`, as before.

### Option B: Meta WhatsApp Cloud API (official, send and receive)

1. In Meta for Developers, create an app and add WhatsApp. Note the **phone number ID**, a **permanent access token**
   and the **app secret**.
2. In `.env`, set `WHATSAPP_CLOUD_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, and a
   `WHATSAPP_VERIFY_TOKEN` you invent.
3. Set the webhook callback URL to `https://<your-domain>/api/integrations/whatsapp/meta`, use your verify token, and
   subscribe to **messages**.
4. **Templates:** WhatsApp only allows free text within 24 hours of the lead's last message. For first messages and
   follow-ups, create an approved template whose body has one variable `{{1}}`. Put its name in
   `WHATSAPP_TEMPLATE_NAME`, and the app puts the approved message into `{{1}}`.

Meta needs a public HTTPS URL, which is your VPS domain (see DEPLOY.md). On a laptop, use a tunnel such as
cloudflared.

## Follow-up sequence

Set this up in **Settings → Plugins → WhatsApp**. The default waits are 24 h, then 48 h, then 7 days.

- When an approved message goes out, the next follow-up is scheduled.
- When it's due, the Sales Writer gets a task, "Follow up 2 of 3: <company>", with the conversation. It drafts the
  follow-up, and the follow-up waits for your approval.
- A reply stops the sequence. You can also stop it per lead from the conversation panel.
- Follow-ups are scheduled work, so they pause while the plan-limit guard is holding.

## Telegram bot

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Add `TELEGRAM_BOT_TOKEN=<token>` to `.env`, then run `docker compose up -d api`.
3. Go to **Settings → Plugins → Telegram → Connect Telegram**. Telegram opens; tap **Start**.

What the bot does:
- **New approvals** arrive with ✅ Approve / ❌ Reject buttons.
- **Alerts:** budget, plan limits, engine switches and lead replies.
- **Agent reports**, such as the 21:00 daily brief.
- **Chat with the Chief:** just type. `/new` starts a fresh chat.
- Commands: `/approvals`, `/brief` (today's report, with no AI call), `/help`, `/stop` (disconnect).

The bot uses long polling, so it needs no public URL and works on a laptop too. Only admins can connect.

## Routines

**Routines** in the sidebar holds recurring or triggered work. Every run creates a task on the board, so you get a
history with status, results and comments.

- **Schedule:** cron in IST, for example `0 9 * * 1` for every Monday at 09:00.
- **Trigger URL:** `POST https://<your-domain>/api/routines/hooks/<secret>`. Any JSON you send is added to the task.
  Use it for website forms or Zapier.
- **Run now** starts a run on demand.
- **Skip while the last run is still open** stops runs from piling up.
