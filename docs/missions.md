# Missions: one request, the whole team, one answer

Give the Chief a job that needs more than one specialist in a normal chat, for example:
"Launch our WhatsApp bot: research competitors, find 5 leads, write a LinkedIn post and a video script."

1. **The Chief plans** a mission. It lists the steps, who does each, and which steps need earlier results.
   - If nobody on the team fits a step, it proposes a hire.
   - The hire card appears in the chat. As soon as you approve, that step goes to the new agent automatically.
     If you reject it, the step is marked blocked.
2. **The specialists work together.**
   - Steps with no dependencies start at once, in parallel.
   - Dependent steps start as soon as their inputs are finished, with those results in their brief.
   - Every agent sees the whole plan and can message a teammate (`team_message`).
3. **One final answer.** When everything is finished (or the rest can't continue), the Chief combines all results
   into one polished answer. It's posted to the same chat, and to Telegram if connected.

The **mission card** in the chat shows each step, who's on it and its live status. Click a finished step to see its
result. Admins can **Cancel mission**. Each step is also a normal task on the Tasks board, with comments and history.

Notes:
- The approval rules don't change. Hires need your OK (unless `AUTO_APPROVE_HIRES=true`), and anything external
  (WhatsApp, email, posts, money) still waits in Approvals.
- Finishing a step doesn't wake the Chief. It only runs again at the end to combine the results. That combine run uses
  read-only tools, so it can't start new work.
- Agents run in parallel (one run per agent at a time). On a subscription engine, `CLI_MAX_CONCURRENT` (default 2)
  caps how many model calls run at once.
