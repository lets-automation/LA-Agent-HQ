# Frontend UX audit: LA Agent HQ (pre-launch)

Auditor: frontend-UX. Scope: `frontend/src` (Next.js 16 client shell, shadcn on Base UI, SWR, sonner).
Method: read every page and shared component; checked each line cited here. No builds, tests or servers were run.
Only two Playwright screenshots exist (`24-project-chat.png`, `25-sidebar-projects.png`), so mobile findings come from reading the classes, not from rendering.

Status: COMPLETE. Every page under `app/` plus the shell, chat, cards, agent tabs, runs, settings sub-sections, `projects/[id]` and the sidebar `chat-list.tsx` were reviewed.

## Summary

The app is in good shape for an internal tool. Wording is mostly plain, icon buttons almost always have `aria-label`, statuses use icon plus text (not colour alone), and many forms disable their submit while busy. The biggest risks before launch:

1. **One crash (BLOCKER).** Opening an agent's Memory tab breaks the page after any thumbs-down feedback has turned into a lesson. There is also no error boundary, so the whole app shows the default Next error screen.
2. **Errors are often shown as "loading" or "empty".** The global SWR config has `shouldRetryOnError: false` and about 25 views never read `error`. When a request fails, the user sees a skeleton forever, or a false empty state. The worst case: Approvals says "Nothing to approve" when the approvals list failed to load.
3. **Deletes with no confirmation.** Tasks, leads, routines (this also kills their trigger URL), watchers, knowledge docs and memory notes are deleted by one tap on a small trash icon.
4. **Dialogs on phones.** The base `DialogContent` has no max height and no scroll, and is centred with a translate. Tall forms (Add lead, New routine, New watcher, approval edits, new company, connected apps, new task) can run past the screen with their top or bottom out of reach.
5. **No per-page titles.** Every tab reads "LA Agent HQ", because every page is a client component and `metadata.title.template` is never used.

## Findings

### BLOCKER

**B1. Agent Memory tab crashes once feedback lessons exist**
- Where: `components/knowledge/memory-notes.tsx:23,28-32,92-93`. The backend writes `source="feedback"` at `backend/app/services/quality.py:74-75` and returns it as-is at `backend/app/api/knowledge.py:121`.
- Why: `SOURCE` only has `human | agent | lesson`. For a feedback note, `SOURCE[n.source]` is `undefined`, and `src.icon` throws a TypeError. There is no `error.tsx` anywhere in `app/`, so the agent profile turns into the generic "Application error" screen. Path to hit it: click 👎 in chat, add a comment, then open that agent's Memory tab.
- Fix: add a `feedback` entry (for example a ThumbsDown icon, "From your feedback") and a fallback (`SOURCE[n.source] ?? SOURCE.agent`). Widen the TS union. Add `app/(app)/error.tsx` (see H1).

### HIGH

**H1. No error boundary, not-found page or global error page**
- Where: `app/` has no `error.tsx`, `global-error.tsx` or `not-found.tsx`. `app/(app)/c/[id]/page.tsx:18` calls `notFound()`, which shows Next's unstyled default 404.
- Why: any render exception, like B1 or a new card kind with unexpected data, blanks the whole app with no way back.
- Fix: add `app/(app)/error.tsx` (a friendly message, a "Try again" button that calls `reset()`, and a link home) inside the shell, plus `app/not-found.tsx` and `app/global-error.tsx`.

**H2. Approvals page shows "Nothing to approve" when the approvals request fails**
- Where: `app/(app)/approvals/page.tsx:13` (no `error` from the `/api/approvals` call) and `:34-38` (the empty state).
- Why: if `/api/approvals` fails, `actions` stays undefined and is treated as `[]`. The Board then sees "Nothing to approve" while WhatsApp or email sends are waiting. Approvals are the main safety control. If `/api/hires` fails, the error shows but the empty state shows under it too.
- Fix: read `error` from both calls. Show an error with a Retry button, and never render the empty state when either call failed.

**H3. SWR errors ignored: skeletons that never end (app-wide)**
- Where: `components/providers.tsx:106` sets `shouldRetryOnError: false`. These views never read `error` and render `<Skeleton>` while `!data`:
  - Routines: `routines/page.tsx:63,120`
  - Watchers: `watchers/page.tsx:34,95`
  - Knowledge docs: `knowledge/page.tsx:40,102`
  - Knowledge search: `knowledge/page.tsx:150` (shows nothing at all)
  - Skills: `skills/page.tsx:243,277` and detail `:246,304`
  - Settings → Company / Kill switch / System: `settings/page.tsx:240-241,258,288,340`
  - Settings → People: `settings/page.tsx:122,147`
  - Companies: `components/settings/companies.tsx:33,96`
  - Activity runs: `activity/page.tsx:52`, which feeds `RunList`'s skeleton at `components/runs/run-list.tsx:115`
  - Agent runs: `agents/[id]/page.tsx:77`
  - Agent inbox: `agents/[id]/page.tsx:44-45`
  - Run detail and timeline: `run-list.tsx:47-48`, `run-timeline.tsx:21-22`
  - Lead conversation: `components/leads/lead-conversation.tsx:23,59`
  - Memory notes: `memory-notes.tsx:39,85`
  - Usage analytics: `components/budget/usage-analytics.tsx:17,114` (this file's own line numbers)
  - Chat cards: `ApprovalCard` at `approval-review.tsx:184-185`, `MissionCard` at `mission-card.tsx:33`, `ResearchCard` at `research-card.tsx:23`, and `TaskCard` in `cards.tsx` (skeleton pill)
  - Agent tabs: Work at `agent-work.tsx:124,127`, History at `agent-history.tsx:48,69`, Quality at `agent-quality.tsx:36,53`
  - Settings sub-sections: Connected apps at `connected-apps.tsx:138`, WhatsApp at `whatsapp-settings.tsx:114-115`, Telegram at `telegram-settings.tsx:14,31`, Chat channels at `chat-channels.tsx:23,37`
  - **Sidebar chat list shows a false empty state:** `components/shell/chat-list.tsx:78` only reads `isLoading`. If `/api/conversations` fails, `chats` is undefined and "No chats yet" shows (`:247,357-360`), so it looks like every chat was lost. Chat search results show a skeleton forever (`:83,266`).
- Why: one 500, an expired session or a deleted record looks like "still loading" forever. The founder can't tell what is broken. MissionCard and ResearchCard also keep polling every 3 s forever, because `refreshInterval` returns 3000 while `!d`. After a session expires, no page sends the user to /login: only the shell's first `/api/auth/me` call does (`components/shell/app-shell.tsx:42-47`).
- Fix: add a small `<LoadError error onRetry={mutate} />` and use the pattern `if (error) … else if (!data) skeleton`. In `SWRConfig` add `onError: (e) => e instanceof ApiError && e.status === 401 && router.replace('/login')`. Make the card pollers stop on error (`(d) => d ? … : 0`, or check `error`). Follow `HireCard`'s "no longer available" pattern (`hire-review.tsx:171`).

**H4. Destructive actions with no confirmation**
- Where:
  - Delete task: `app/(app)/tasks/[id]/page.tsx:106` (a trash icon next to the title)
  - Delete lead: `leads/page.tsx:294`
  - Delete routine: `routines/page.tsx:157` (this also invalidates the trigger URL that outside forms or Zapier call)
  - Delete watcher: `watchers/page.tsx:130`
  - Delete knowledge doc: `knowledge/page.tsx:134`
  - Delete memory note: `memory-notes.tsx:109`
  - Cancel a running mission: `mission-card.tsx:~115-123` (ghost button, no busy state)
  - Deactivate a user: `settings/page.tsx:179` (reversible, but there's no confirm)
  - Delete a quality check: `components/agents/agent-quality.tsx:95`
  - Remove a connected app (MCP): `components/settings/connected-apps.tsx:94`
- Why: a single mis-tap, which is easy on a phone with 28 px icon buttons, permanently deletes data. There is no undo. Retiring an agent and deleting a company already use AlertDialogs (`agents/[id]/page.tsx:396`, `companies.tsx:215`), so the app is inconsistent.
- Fix: use the existing `AlertDialog` for every delete, or delete optimistically with a sonner "Undo" toast. Disable the button while the request is running.

**H5. Base dialog doesn't fit small screens: tall forms get cut off**
- Where: `components/ui/dialog.tsx:56` (`fixed top-1/2 -translate-y-1/2`, no `max-h`, no `overflow-y-auto`). Dialogs that don't override it:
  - Add/Edit lead: `leads/page.tsx:309` (8 fields plus notes, one column under 640 px)
  - Routine: `routines/page.tsx:191`
  - Watcher: `watchers/page.tsx:142`
  - Approval edit: `approval-review.tsx:133` (one 6-row textarea per field)
  - New company: `companies.tsx:148`
  - Connected app: `connected-apps.tsx:191`
  - Quality check: `agent-quality.tsx:147`
  - New skill: `skills/page.tsx:310`
  - New task: `new-task-dialog.tsx:66`
  - Project: `project-dialog.tsx:79`
- Why: on a 360×640 phone, especially with the keyboard open, the title and the Save/Cancel footer go off-screen. A fixed, centred element can't be scrolled, so the user can't save. Only the agent, hire and run dialogs add `max-h-[90vh] overflow-y-auto`.
- Fix: put `max-h-[calc(100dvh-2rem)] overflow-y-auto` in the base `DialogContent` class (and do the same in `alert-dialog.tsx`). Optionally make the footer sticky.

### MEDIUM

**M1. No per-page document titles**
- Where: `app/layout.tsx:9-12` defines `template: "%s · LA Agent HQ"`, but every page is `"use client"` and none sets `document.title` or exports metadata. `grep document.title` finds nothing.
- Why: every browser tab and history entry reads "LA Agent HQ". With several tabs open (a chat, the task board, approvals) you can't tell them apart, and screen readers announce no page change.
- Fix: add a tiny `useDocumentTitle(title)` hook (or a `<title>` element, which React 19 supports) on each page. Use the chat title, agent name or task title on detail pages.

**M2. Hover-only toolbars can't be seen by keyboard users**
- Where: these all use `md:opacity-0 md:group-hover:opacity-100` with no focus rule:
  - Message actions (Copy, 👍/👎, Regenerate): `components/chat/message.tsx:80`
  - Memory note edit/delete: `memory-notes.tsx:105`
  - The "⋯" options trigger on every sidebar chat row and project row: `components/shell/chat-list.tsx:180,318`. This is the only way to rename, pin, move, archive or delete a chat, and the trigger is just `p-1` (about 24 px).
- Why: on desktop, tabbing focuses invisible buttons. Fix: add `md:group-focus-within:opacity-100` (and `focus-visible:opacity-100` on the buttons). The code-block copy button in `markdown.tsx:24` already does this.

**M3. Chat header is hidden on mobile**
- Where: `components/chat/chat-view.tsx:277` (`hidden … md:flex`). The mobile top bar shows `titleFor(pathname)`, which is "Chat" for every chat (`components/shell/nav.ts:24-27`).
- Why: on a phone you can't see the chat title, which agent you are talking to (Chief or a specialist), or the project. This matters because chats with different agents behave differently.
- Fix: show a compact title line on mobile, or pass the chat title into the shell's mobile header.

**M4. Slides deliverables preview as raw JSON**
- Where: `app/(app)/deliverables/[id]/page.tsx:125-126` renders `<Markdown>{d.content}</Markdown>` for every kind except dataset and link. `make_slides` stores the deck as JSON (`backend/app/tools/files.py:56`) and `GET /api/deliverables/{id}` returns it unchanged (`backend/app/api/tasks.py:287`).
- Why: the founder opens a deck and sees a wall of JSON.
- Fix: for `kind === "slides"`, parse the JSON and render a simple slide list (title, bullets, notes), or show "PowerPoint deck: N slides" plus the download button.

**M5. Double submits (no busy state)**
- Where:
  - New goal: `tasks/page.tsx:182`
  - Watcher Save: `watchers/page.tsx:45,213` (`save()` has no busy flag)
  - Lead Save: `leads/page.tsx:96,344`
  - Memory note Save: `memory-notes.tsx:50,150`
  - New skill Create: `skills/page.tsx:250,340`
  - Add person: `settings/page.tsx:135,228`
  - Budget limit Save: `budget/page.tsx:254`
  - Agent "Run now" and "Chat": `agents/[id]/page.tsx:143-159`
  - Routine Run-now: `routines/page.tsx:151`
  - Chat suggestion chips: `chat-view.tsx:258-266` (they call `send` with no `busy` guard)
  - Add quality check: `agent-quality.tsx:177-178`
  - Run all checks: `agent-quality.tsx:64`
  - Rename chat: `chat-list.tsx:409`
- Why: a double tap creates duplicate goals, watchers or notes, or shows an error toast for duplicates.
- Fix: add a `busy` state that disables the button, as `NewTaskDialog` already does.

**M6. Skills editor throws away unsaved edits**
- Where: `skills/page.tsx:304`. The `Editor` key includes `detail.agents.length` and `company_wide`. Ticking an agent checkbox (`:196-200`) or the style-guide switch (`:177-181`) calls `onSaved()`, which refetches. The key changes and the editor remounts.
- Why: type new instructions, tick an agent, and the typed text is silently lost.
- Fix: key the editor on `detail.id` and `detail.version` only, or block those toggles while the form is dirty.

**M7. Tasks: goals can't be used on phone or tablet, and board drag is doubtful on touch**
- Where: the goal tree and the only "New goal" button are in `aside className="hidden w-64 shrink-0 lg:block"` (`tasks/page.tsx:270`). The kanban uses only `PointerSensor` plus `KeyboardSensor` (`:202`), and cards have no `touch-action` (`:38-43`).
- Why: below 1024 px you can't filter by goal or create a goal. On touch screens, `PointerSensor` without `touch-action: none` usually loses to the browser's scroll (pointercancel), so cards may not drag, and a swipe that starts on a card may scroll or drag unpredictably. **Needs verification on a real phone.** Status can still be changed on the task page.
- Fix: show goals as a `<select>` filter on small screens. Add a `TouchSensor` with `{ delay: 200, tolerance: 5 }`.

**M8. "New task" ignores the selected goal**
- Where: `tasks/page.tsx:330` passes `defaultGoal={goal}`, but `new-task-dialog.tsx:31` only uses it as the initial `useState`. The dialog is always mounted, so the goal is fixed at first render (null). Goal and priority also aren't reset after a create (`:51-54`).
- Fix: reset the state when `open` becomes true (key the dialog on `open`/`defaultGoal`, or sync on open).

**M9. Duplicate element IDs on Settings break label links**
- Where: `settings/page.tsx:92-93,101-102` (`co-name`, `co-mission`) and `components/settings/companies.tsx:155-157,167-168` use the same IDs. Both are in the DOM while the New company dialog is open.
- Why: the dialog's labels point to the Settings form fields behind the modal, so screen readers lose the names, and clicking a label tries to focus a field outside the focus trap.
- Fix: rename the dialog IDs to `new-co-name` and `new-co-mission`, or use `useId()`.

**M10. Mission and research cards poll forever on error; Cancel mission has no confirm or busy state**
- Where: `mission-card.tsx:33`, `research-card.tsx:23` (polling); `mission-card.tsx:~110-123` (Cancel).
- Covered by H3 and H4. Listed separately because it costs a request every 3 s per card in every open chat.

**M11. Raw cron expressions in forms meant for a non-technical founder**
- Where: `components/agents/agent-form.tsx:112-119` ("Heartbeat (cron, IST)", placeholder `0 9 * * *`) and `routines/page.tsx:231-240` ("Schedule (cron, IST)", which does have presets).
- Why: the founder is not technical. `describeCron` gives friendly feedback, but the agent form has no presets at all.
- Fix: reuse the routine presets (or a small "Every day at [time]" picker) in `AgentForm`, and keep the cron box under "Advanced".

**M12. Misleading help text**
- Where: `components/agents/heartbeat-checklist.tsx:32` says "Set a heartbeat schedule on the Overview tab", but the Overview tab has no schedule editor. It's in the Edit dialog (`agents/[id]/page.tsx:172`).
- Fix: "Set a heartbeat schedule with Edit (top right) for the checklist to run."

### LOW

- **L1. No app icons or manifest.** There's only `app/favicon.ico`: no `apple-icon`, `icon.png` or `manifest`. On a phone, "Add to Home Screen" shows a screenshot or letter. Fix: add `app/icon.png`, `app/apple-icon.png` (180×180) and `app/manifest.ts` with name, theme and `display: standalone`.
- **L2. Touch targets are small.** Base sizes: `size="sm"` is 28 px, `icon-sm` is 28 px, default is 32 px (`components/ui/button.tsx:23-31`). The file-chip remove button in the composer is a bare 14 px icon (`composer.tsx:95`). The alert remove X is about 22 px (`alerts-bell.tsx:116-128`). Download links are `p-1.5` (`deliverable-list.tsx:23-29`, `cards.tsx` DeliverableCard, `knowledge/page.tsx:126`). These meet WCAG 2.2 AA (24 px) but fall short of the 44 px guideline for phones. Consider `max-md:size-9` on the icon variants.
- **L3. Nested interactive elements and keyboard reach in the alerts menu.** The X button sits inside a `DropdownMenuItem` (`alerts-bell.tsx:98-128`), and "Mark all read" / "Clear all" are plain buttons inside `DropdownMenuLabel` (`:78-86`). The menu's arrow-key focus doesn't reach them, so keyboard users can't dismiss individual alerts. Fix: make them separate `DropdownMenuItem`s, or show the alerts in a Popover. `markAll()` (`:32-35`) also has no catch, so a failure is an unhandled rejection.
- **L4. `EmptyState` is a page-level component (it has its own `h1`, page padding and max-width) used inside pages and tabs.** Examples: `routines/page.tsx:123`, `watchers/page.tsx:98`, `skills/page.tsx:280`, `agent-history.tsx:70`, `agent-quality.tsx:76`, `agent-work.tsx:130`, `connected-apps.tsx:185`, `projects/[id]/page.tsx:82`. The result is two `h1`s per page on desktop (`empty-state.tsx:132`) and doubled padding. Fix: add a `bare` variant without the heading or wrapper, or turn the title into an `h2`/`p`.
- **L5. Lead form inputs use generic types.** Website, phone and email are all `type="text"` (`leads/page.tsx:327`). Use `url`, `tel` and `email` so phones show the right keyboard.
- **L6. Lead empty state ignores filters.** "No leads yet. The Lead Hunter adds 15–25 every morning…" shows even when a filter or search is hiding existing leads (`leads/page.tsx:220-223`). Show "No leads match these filters" when params are set.
- **L7. Pipeline chips use `role="tablist"` / `role="tab"`** (`leads/page.tsx:167-187`) with no tabpanel and no arrow-key handling. Use `aria-pressed` toggle buttons instead.
- **L8. Hard-coded company and agent names that client companies (Phase 9) will see.**
  - "what agents know about Lets Automation": `knowledge/page.tsx:186`
  - "Word with the Lets Automation letterhead": `deliverables/[id]/page.tsx:90`
  - Surat and textile chat suggestions: `chat-view.tsx:46-51`
  - "The Sales Writer drafts the answer": `lead-conversation.tsx:55`
  - "{n} of 15 seats filled", where 15 is `MAX_AGENTS`, which is configurable: `agents/page.tsx:98`
  - Fix: use the company name from `/api/company` and the system limits.
- **L9. Technical wording.**
  - "HTTP allowlist … http_request": `settings/page.tsx:105`
  - "Agent runs execute in Worker container / API process": `settings/page.tsx:366`
  - "chunks", "embedding model changed", "knowledge_search", "relevance 0.83": `knowledge/page.tsx:120,165,172`
  - "Is the worker running?": `needs-attention.tsx:112`
  - Raw tool IDs like `web_search` in monospace in the agent Tools tab and form: `agents/[id]/page.tsx:308`, `agent-form.tsx:146`
  - `.env` / `docker compose up -d api worker` instructions: `companies.tsx:128,182-183`, `ai-engines.tsx:518`
  - Fix: use friendly labels with the technical term in a tooltip, and link to the docs.
- **L10. Mobile header titles.** `/deliverables/*` shows "Chat" (`nav.ts:24-27`). Most pages repeat their own `h1` under the mobile header; `EmptyState` hides its own (`md:block`), so the pages are inconsistent.
- **L11. Some skeletons are wider than a phone.** `h-8 w-96` (384 px) at `tasks/[id]/page.tsx:73` and `deliverables/[id]/page.tsx:55`. The four `w-72` kanban skeletons in a non-scrolling flex (`tasks/page.tsx:275-278`) cause horizontal page scroll while loading.
- **L12. Task page aside order on mobile.** Status, Assignee and Priority come after Discussion and Runs (`tasks/[id]/page.tsx:112,186`), so on a phone you scroll through everything to change status. Use `order-first lg:order-none`, or a compact status row under the title.
- **L13. Labels missing on some textareas.** The reject-comment textareas in `hire-review.tsx:153` and `approval-review.tsx:167` rely on placeholders. The composer textarea (`composer.tsx:102-122`) relies on its placeholder too. Add `aria-label`.
- **L14. The "Thinking" indicator** has `aria-label` on a plain `div` with no role (`message.tsx:64`), so it isn't announced. Use `role="status"` and sr-only text.
- **L15. Budget page.** The hero label says "Spent this month" even when browsing a past month (`budget/page.tsx:87`). The Next-month arrow goes into the future with nothing to show (`:70`).
- **L16. Info only in hover `title`s.** Run timeline bar details (`run-timeline.tsx:41-46`), the lead fit reason (`leads/page.tsx:265`), and the reason Skills "Run tests" is disabled (`skills/page.tsx:149`). Phones and keyboards never see them.
- **L17. Activity live feed.** `JSON.parse` has no try (`activity/page.tsx:59`). If the SSE request gets a 401, EventSource stops for good and the badge shows "Connecting…" forever (`:56-57,73`).
- **L18. Muted text contrast in light mode.** `--muted-foreground: oklch(0.556 0 0)` (about #737373, `app/globals.css:68`) is 4.74:1 on white, which passes, but about 4.35:1 on `--muted` (#f5f5f5, `:67`). That fails AA for the small grey text used on `bg-muted` surfaces: composer file chips, mission step results, the lead conversation "Them" bubbles, `bg-muted/50` comment bubbles. Many labels are also `text-[10px]` or `text-[11px]`. Fix: darken light `--muted-foreground` slightly (for example oklch(0.50 0 0)) and use 12 px as the minimum size. Dark mode is fine (about 5.6:1 or better).
- **L19. Sidebar chat-list small issues.** `localStorage.setItem` in `toggle` has no try/catch (`chat-list.tsx:109`); with blocked storage (Safari private mode, strict settings), expanding a project throws. The rename dialog closes and drops the typed title even when the save failed (`:128-132`, because `patchChat` swallows the error). Archived-chat delete uses `window.confirm` (`:498`) while everything else uses AlertDialog. The project chevron button is about 26 px (`:306`). Recent has no limit or "show more", so it grows without bound (`:356-365`).
- **L20. Abbreviation in the quality history.** A failed run shows "err" (`agent-quality.tsx:107`). Use "Error" or an icon with a label.
- **L21. Project icon picker.** `role="radiogroup"` / `role="radio"` buttons have no arrow-key navigation or roving tabindex (`components/chat/project-dialog.tsx:97-110`). That's acceptable as buttons with `aria-pressed`, or implement the radio keyboard pattern.
- **L22. The "Manage companies" link goes to `/settings#companies`** (`company-switcher.tsx:65`), but `#companies` only renders after `/api/companies` loads (`companies.tsx:96-98`), so the page probably doesn't scroll there. **Needs verification.**

## Per-page table

Legend: ✅ handled · ❌ missing/wrong · ⚠️ partial. Mobile is judged from the code (no renders).

| Page / view | Loading | Empty | Error | Mobile | Notes |
|---|---|---|---|---|---|
| /login | ✅ (button spinner) | n/a | ✅ role=alert | ✅ | Clean. |
| Shell (sidebar, banners) | ✅ ShellSkeleton | n/a | ✅ /me error + retry | ✅ Sheet drawer | 401 only handled on first load (H3). |
| / (new chat) | ⚠️ agent list may be empty | ✅ greeting + suggestions | ⚠️ toast only | ✅ | Suggestion chips have no busy guard (M5). |
| /c/[id] | ✅ | n/a | ⚠️ text only, no retry | ⚠️ no title or agent on mobile (M3) | Hover-only toolbar (M2). |
| Chat cards (hire/approval/mission/research/task) | ✅ | n/a | ❌ except HireCard | ✅ | Poll forever on error (H3, M10). |
| /agents | ✅ | n/a (Chief always exists) | ✅ | ✅ | Hard-coded 15 (L8). |
| /agents/[id] | ✅ | ✅ (inbox, duties, chats) | ⚠️ main ✅, runs/inbox/tabs ❌ | ⚠️ 9 tabs scroll; wraps OK | Memory tab crash (B1). |
| /org | ✅ | n/a | ✅ | ⚠️ drag-to-reparent on touch | Keyboard/touch fallback = Edit dialog. |
| /tasks (board/list) | ✅ | ⚠️ list ✅, board shows empty columns | ✅ (but skeleton also shows) | ⚠️ goals hidden < lg; touch drag (M7) | |
| /tasks/[id] | ✅ | ✅ deliverables; discussion has no empty text | ✅ | ⚠️ controls at bottom (L12) | One-tap delete (H4). |
| /deliverables/[id] | ✅ | n/a | ✅ | ✅ (tables scroll) | Slides show JSON (M4). |
| /approvals | ✅ | ✅ | ❌ approvals error hidden behind empty state (H2) | ✅ | |
| /activity | ⚠️ runs skeleton forever on error | ✅ | ❌ runs; SSE "Connecting…" forever | ✅ | |
| /routines | ✅ | ✅ (nested EmptyState) | ❌ | ⚠️ dialog overflow (H5) | One-tap delete (H4). |
| /watchers | ✅ | ✅ (nested EmptyState) | ❌ | ⚠️ dialog overflow | One-tap delete; Save double submit. |
| /leads | ✅ | ⚠️ ignores filters (L6) | ✅ | ⚠️ table scrolls; dialog overflow | One-tap delete (H4). |
| /knowledge | ✅ | ✅ memory; docs list blank when empty (drop zone shown) | ❌ docs + search | ✅ | One-tap delete (H4). |
| /skills | ✅ | ✅ | ❌ | ⚠️ list above editor, no scroll-to | Unsaved edits lost (M6). |
| /budget | ✅ | ✅ per model / usage | ✅ main, ❌ analytics | ✅ | L15. |
| /settings | ✅ | n/a | ❌ company/users/system/apps/WhatsApp/Telegram/channels; ✅ AI engine, health | ✅ (long single page, no section nav) | Duplicate IDs (M9); one-tap app removal (H4). |
| Agent tabs (Work/History/Quality/Memory) | ✅ | ✅ (nested EmptyState) | ❌ | ✅ | Memory crash (B1); check delete (H4). History restore has confirm + busy ✅. |
| /projects/[id] | ✅ | ✅ (nested EmptyState) | ✅ message + "Back to chat" | ✅ buttons wrap, titles truncate | Good. No page title (M1); dialog has no max-height (H5). |
| Sidebar chat list | ✅ | ⚠️ "No chats yet" also shown on error | ❌ list + search | ✅ (⋯ always visible under md) | Hover-only ⋯ on desktop (M2); L19. Chat and project deletes are confirmed ✅. |

## What's already good (keep it)
- Icon-only buttons almost always have a specific `aria-label` ("Delete {name}", "Options for {chat}"), and status pills use icon plus text.
- Plain-language error messages: `lib/api.ts` maps network and 5xx errors to friendly text, and toasts use the server's `detail`.
- Chat delete, project delete, retiring an agent, deleting a company (type the name to confirm), restoring an agent version and the kill switch all have proper confirms.
- Mobile shell: Sheet drawer, menu button with a label, `viewport` + `themeColor`, the composer uses 16 px text on mobile (no iOS zoom), tables scroll inside `overflow-x-auto`.
- `ProjectDialog`, `NewTaskDialog`, Companies create and the AI engine forms disable themselves while saving.
