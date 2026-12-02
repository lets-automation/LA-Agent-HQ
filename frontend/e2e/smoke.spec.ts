import { expect, test as base, type Page } from "@playwright/test";

/** Every test fails on browser console errors / uncaught exceptions (what the Next dev overlay shows as "Issues"). */
const test = base.extend<{ consoleErrors: string[] }>({
  consoleErrors: [
    async ({ page }, use) => {
      const errors: string[] = [];
      page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
      page.on("pageerror", (e) => errors.push(String(e)));
      await use(errors);
      expect(errors, "browser console errors").toEqual([]);
    },
    { auto: true },
  ],
});

const EMAIL = "e2e@example.com";
const PASSWORD = "e2e-password-123";
const SHOTS = "test-results/screens";

/** Minimal valid one-page PDF containing `line` (mirrors backend/tests/pdf.py). */
function makePdf(line: string): Buffer {
  const stream = `BT /F1 14 Tf 20 100 Td (${line}) Tj ET`;
  const objs = [
    "<</Type/Catalog/Pages 2 0 R>>",
    "<</Type/Pages/Kids[3 0 R]/Count 1>>",
    "<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 144]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
    `<</Length ${stream.length}>>stream\n${stream}\nendstream`,
    "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
  ];
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objs.forEach((body, i) => {
    offsets.push(out.length);
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  out += offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("");
  out += `trailer<</Size ${objs.length + 1}/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}

/** A sidebar page link: pages that aren't quick links live under "More" (opened when needed). */
async function navLink(page: Page, label: string) {
  const link = page.getByRole("link", { name: new RegExp(`^${label}( \\d+)?$`) }).first();
  if (!(await link.isVisible())) await page.getByRole("button", { name: /^More/ }).first().click();
  return link;
}

async function login(page: Page) {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page.getByRole("heading", { name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
}

test("chat with the Chief, upload a PDF, see the cost on the Budget page", async ({ page }) => {
  await login(page);
  await page.screenshot({ path: `${SHOTS}/01-home.png` });

  // Start a chat from a suggestion: streams Markdown (table + code) and shows the web-search step.
  await page.getByRole("button", { name: /Plan this week's goals/ }).click();
  await expect(page).toHaveURL(/\/c\/\d+$/);
  const answer = page.locator("main");
  await expect(answer.getByRole("cell", { name: "Textile leads" })).toBeVisible();
  await expect(answer.locator("pre code")).toContainText("hello from the Chief");
  await expect(answer.getByRole("button", { name: /1 action/ })).toBeVisible();
  // The sidebar picks up the generated title.
  await expect(page.getByRole("link", { name: "Weekly growth plan" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/02-chat.png` });

  // Upload a PDF and ask about it.
  await page.locator('input[type="file"]').setInputFiles({ name: "pricing.pdf", mimeType: "application/pdf", buffer: makePdf("Our setup price is 49999 rupees") });
  await expect(page.getByText("pricing.pdf").first()).toBeVisible();
  await page.getByPlaceholder(/Message Chief/).fill("What is our setup price?");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(answer.getByText("₹49999")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/03-pdf.png` });

  // Rename the chat from the sidebar.
  await page.getByRole("button", { name: "Options for Weekly growth plan" }).click();
  await page.getByRole("menuitem", { name: "Rename" }).click();
  await page.getByLabel("Chat title").fill("Textile push");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("link", { name: "Textile push" })).toBeVisible();

  // Budget page shows the spend from these calls.
  await (await navLink(page, "Budget")).click();
  await expect(page.getByRole("heading", { name: "Budget" })).toBeVisible();
  await expect(page.getByText(/limit · \d+ AI calls/)).toBeVisible();
  await expect(page.getByRole("list", { name: "Usage by person" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "claude-opus-5-5" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/04-budget.png`, fullPage: true });

  // Dark mode + mobile layout render.
  await page.emulateMedia({ colorScheme: "dark" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Needs you" })).toBeVisible(); // Today has loaded, not just its skeleton
  await page.screenshot({ path: `${SHOTS}/05-mobile-dark.png` });
  await page.getByRole("region", { name: "Your team" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/05b-mobile-dark-team.png` });
});

test("the Chief proposes a hire, the Board approves it from Today, the agent joins the org chart", async ({ page }) => {
  await login(page);
  // Today (the home page): the day's overview under the ask box.
  for (const name of ["Needs you", "Working now", "Delivered", "Your team"]) await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByRole("region", { name: "Your team" }).getByRole("link", { name: /Chief/ })).toBeVisible();

  await page.getByRole("button", { name: /track competitor AI agencies/ }).click();
  const card = page.locator("main").getByText("Hire proposal from Chief");
  await expect(card).toBeVisible();
  await expect(page.getByRole("link", { name: "Approvals" }).getByText("1")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/06-hire-card.png` });

  // Back on Today the proposal waits under "Needs you": approve it right there.
  await page.getByRole("link", { name: "Today" }).click();
  await expect(page).toHaveURL(/\/$/);
  const waiting = page.getByRole("list", { name: "Things waiting for you" }).getByRole("listitem").filter({ hasText: "Hire proposal from Chief" });
  await expect(waiting).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/06b-today.png`, fullPage: true });
  await waiting.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Competitor Watcher has joined the team.")).toBeVisible();
  await expect(waiting).toHaveCount(0);

  await (await navLink(page, "Org chart")).click();
  await expect(page.locator(".react-flow").getByText("Competitor Watcher")).toBeVisible();
  await expect(page.locator(".react-flow").getByText("The Board")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/07-org.png` });

  await page.getByRole("link", { name: "Agents" }).click();
  await expect(page.getByText("8 of 15 seats filled")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/08-agents.png`, fullPage: true });

  await page.getByRole("link", { name: /Competitor Watcher/ }).click();
  await expect(page.getByRole("heading", { name: "Competitor Watcher" })).toBeVisible();
  await page.getByRole("tab", { name: "Instructions" }).click();
  await expect(page.getByRole("textbox", { name: "Instructions" })).toHaveValue(/track competitor AI agencies/);
  await page.screenshot({ path: `${SHOTS}/09-profile.png` });
});

test("delegation: tasks are created, executed and reported back with deliverables", async ({ page }) => {
  test.setTimeout(90_000);
  await login(page);
  await page.getByRole("button", { name: /top 10 diamond companies/ }).click();
  const main = page.locator("main");
  await expect(main.getByText("Task created").first()).toBeVisible();
  await expect(main.getByRole("link", { name: /Research top 10 diamond companies/ })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/10-delegated.png` });

  // The specialists work in the background; the Chief reviews and reports back into this chat.
  await expect(main.getByText("Both tasks are done").first()).toBeVisible({ timeout: 45_000 });
  await expect(main.getByText("Deliverable ready").first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/11-report.png` });

  await main.getByRole("link", { name: "Top 10 diamond companies in Surat", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "Top 10 diamond companies in Surat" }).first()).toBeVisible();
  await expect(page.getByRole("cell", { name: "Kiran Gems" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Word" })).toHaveAttribute("href", /format=docx/);

  await page.getByRole("link", { name: "Tasks" }).first().click();
  await expect(page.getByRole("heading", { name: "Tasks" })).toBeVisible();
  const done = page.getByLabel("Done column");
  await expect(done.getByRole("link", { name: /Research top 10 diamond/ })).toBeVisible();
  await expect(done.getByRole("link", { name: /Draft outreach/ })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/12-kanban.png` });

  await done.getByRole("link", { name: /Research top 10 diamond/ }).click();
  await expect(page.getByLabel("Goal chain")).toContainText("Win diamond-sector clients");
  await expect(page.getByRole("heading", { name: "Result" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/13-task.png`, fullPage: true });

  // Every agent has a Work & progress log: what it was asked, what it delivered, finished or not.
  await page.getByRole("link", { name: "Agents" }).first().click();
  await page.getByRole("link", { name: /Research Analyst/ }).first().click();
  await page.getByRole("tab", { name: "Work & progress" }).click();
  await expect(page.getByText(/\d+ of \d+ finished/)).toBeVisible();
  const log = page.getByRole("list", { name: "Research Analyst work log" });
  await log.getByText("Research top 10 diamond companies in Surat").click();
  await expect(log.getByText("What was asked")).toBeVisible();
  await expect(log.getByText("Table with sources.")).toBeVisible();
  await expect(log.getByText("What it delivered")).toBeVisible();
  await expect(log.getByRole("link", { name: "Top 10 diamond companies in Surat" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/22-agent-work.png`, fullPage: true });
});

test("runtime: watch a run live, external action waits in Approvals, kill switch", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Activity" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();

  // The Board assigns a task; the Content Marketer drafts a LinkedIn post (external -> needs approval).
  const agents = (await (await page.request.get("/api/agents")).json()) as { id: number; name: string }[];
  const marketer = agents.find((a) => a.name === "Content Marketer")!;
  const created = await page.request.post("/api/tasks", {
    data: { title: "LinkedIn post about our WhatsApp bot", assignee_id: marketer.id },
    headers: { Origin: "http://localhost:3001" },
  });
  expect(created.status()).toBe(201);

  const feed = page.getByLabel("Live feed");
  await expect(feed.getByText("Content Marketer started working")).toBeVisible();
  await expect(feed.getByText(/Content Marketer asks for approval/)).toBeVisible();
  await expect(feed.getByText(/Content Marketer finished — succeeded/)).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/14-activity.png` });

  // Nothing was posted: it waits in Approvals. Edit the text, then approve.
  await page.getByRole("link", { name: /Approvals/ }).click();
  await expect(page.getByText("Post on LinkedIn")).toBeVisible();
  await expect(page.getByText(/replies in 2 minutes/)).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/15-approval.png` });
  await page.getByRole("button", { name: "Edit" }).first().click();
  await page.getByRole("dialog").getByLabel("Text", { exact: true }).fill("We automated WhatsApp order intake for a Surat textile mill — replies now take 2 minutes.");
  await page.getByRole("button", { name: "Approve edited version" }).click();
  await expect(page.getByText("Recently decided")).toBeVisible();
  await expect(page.getByText(/LinkedIn isn't connected, so it was not auto-posted/)).toBeVisible();

  // Health dashboard + kill switch.
  await (await navLink(page, "Settings")).click();
  const checks = page.getByRole("list", { name: "Health checks" });
  await expect(checks.getByText("Database")).toBeVisible();
  await expect(checks.getByText(/No backup recorded yet/)).toBeVisible();
  await checks.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/21-health.png` });
  await page.getByRole("button", { name: "Pause everything" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Pause everything" }).click();
  await expect(page.getByText("The company is paused.")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/16-paused.png` });
  await page.getByRole("status").getByRole("button", { name: "Resume" }).click();
  await expect(page.getByText("The company is paused.")).toBeHidden();
});

test("knowledge & memory: upload, search, company notes, lessons learned", async ({ page }) => {
  await login(page);
  await (await navLink(page, "Knowledge")).click();
  await expect(page.getByRole("heading", { name: "Knowledge" })).toBeVisible(); // else the old page's chat input is still there
  await page.locator('input[type="file"]').setInputFiles([
    { name: "pricing-2026.md", mimeType: "text/markdown", buffer: Buffer.from("# Pricing 2026\n\nWhatsApp chatbot: Rs 40,000 setup plus Rs 3,000 per month.") },
    { name: "services.md", mimeType: "text/markdown", buffer: Buffer.from("# Services\n\nERP integrations and document automation for Gujarat manufacturers.") },
  ]);
  const docs = page.getByLabel("Documents");
  await expect(docs.getByLabel("Indexed")).toHaveCount(2);
  await expect(docs.getByText("pricing 2026")).toBeVisible();

  await page.getByRole("tab", { name: "Try a search" }).click();
  await page.getByLabel("Search the knowledge base").fill("whatsapp chatbot price per month");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByText(/\[1\] pricing 2026/)).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/17-knowledge-search.png` });

  await page.getByRole("tab", { name: "Company memory" }).click();
  await page.getByRole("button", { name: "Add note" }).click();
  await page.getByRole("dialog").getByLabel("Title").fill("Pricing policy");
  await page.getByRole("dialog").getByLabel("Note", { exact: true }).fill("Never quote below Rs 30,000 setup without asking the Board.");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByLabel("Memory notes").getByText("Pricing policy")).toBeVisible();

  // The Research Analyst finished a task earlier (delegation test) -> it got a short lesson note.
  await page.getByRole("link", { name: "Agents" }).click();
  await page.getByRole("link", { name: /Research Analyst/ }).first().click();
  await page.getByRole("tab", { name: "Memory" }).click();
  await expect(page.getByLabel("Memory notes").getByText(/Lesson: Research top 10 diamond companies/)).toBeVisible();
  await expect(page.getByText("Add a sources column")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/18-agent-memory.png` });
});

test("leads & outreach: CSV import, pipeline, WhatsApp draft waits for approval", async ({ page }) => {
  await login(page);
  await (await navLink(page, "Leads")).click();
  await expect(page.getByRole("heading", { name: "Leads" })).toBeVisible();
  await page.locator('input[type="file"]').setInputFiles({
    name: "leads.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "Company Name,Sector,Location,Web,Mobile,Score\nKiran Gems,Diamond,Surat,kirangems.com,+91 98250 11111,8\nCity Hospital,Healthcare,Surat,,0261 2345678,7\nKiran Gems,Diamond,Surat,https://www.kirangems.com,,\n",
    ),
  });
  await expect(page.getByText(/Imported 3 rows: 2 new/)).toBeVisible();
  await expect(page.getByRole("cell", { name: /Kiran Gems/ }).first()).toBeVisible();
  await page.getByRole("tab", { name: /^New/ }).click();
  await expect(page.getByRole("tab", { name: /^New/ })).toHaveAttribute("aria-selected", "true");
  await page.screenshot({ path: `${SHOTS}/19-leads.png` });

  // The Sales Writer drafts a WhatsApp follow-up; nothing is sent until the Board approves.
  const agents = (await (await page.request.get("/api/agents")).json()) as { id: number; name: string }[];
  const writer = agents.find((a) => a.name === "Sales Writer")!;
  await page.request.post("/api/tasks", {
    data: { title: "Follow up with Kiran Gems on WhatsApp", assignee_id: writer.id },
    headers: { Origin: "http://localhost:3001" },
  });
  await page.getByRole("tab", { name: /Draft waiting/ }).click();
  await expect(page.getByRole("cell", { name: /Kiran Gems/ }).first()).toBeVisible({ timeout: 20_000 });

  await page.getByRole("link", { name: /Approvals/ }).click();
  await expect(page.getByText("Send WhatsApp message")).toBeVisible();
  await expect(page.getByText(/Namaste Kiran Gems team/)).toBeVisible();
  await page.getByRole("button", { name: "Approve" }).first().click();
  await expect(page.getByText(/WhatsApp isn't connected/).first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/20-whatsapp-approved.png` });
});

test("every page and every agent tab opens without errors (incl. run timeline)", async ({ page }) => {
  test.setTimeout(120_000);
  await login(page);
  // Budget limit just above today's spend, so the next chat turn fires a real "80% of budget" alert.
  const before = await (await page.request.get("/api/budget")).json();
  await page.request.patch("/api/company", { data: { monthly_budget_usd: Math.round((before.spent + 0.02) * 10000) / 10000 } });
  // A chat turn first, so the Chief has at least one run with a timeline (the test also passes on its own).
  await page.getByRole("button", { name: /Plan this week's goals/ }).click();
  await expect(page.locator("main").getByRole("cell", { name: "Textile leads" })).toBeVisible();
  await page.request.patch("/api/company", { data: { monthly_budget_usd: 90 } });

  // A 👎 with a comment becomes a "feedback" lesson in the agent's memory (the Memory tab used to crash on it).
  await page.locator("main").getByRole("button", { name: "Bad answer" }).last().click();
  await page.getByRole("dialog").getByLabel("What was wrong").fill("Always add a sources column.");
  await page.getByRole("dialog").getByRole("button", { name: "Send" }).click();

  // Alerts can be removed from the bell, one by one or all at once.
  await page.reload();
  await page.getByRole("button", { name: /^Alerts, \d+ unread/ }).click();
  const remove = page.getByRole("button", { name: /^Remove alert: .*80% of this month's budget/ });
  await expect(remove).toBeVisible();
  await remove.click();
  await expect(remove).toHaveCount(0);
  await page.keyboard.press("Escape");
  // Sidebar: 4 quick links on top, the rest grouped under "More"; any page can be pinned to the quick links.
  const quickNav = page.getByRole("navigation", { name: "Quick links" });
  await expect(quickNav.getByRole("link")).toHaveCount(4);
  await (await navLink(page, "Leads")).isVisible();
  const more = page.getByRole("navigation", { name: "More pages" });
  await expect(more.getByText("Business", { exact: true })).toBeVisible();
  await more.getByRole("button", { name: "Add Leads to quick links" }).click();
  await expect(quickNav.getByRole("link", { name: "Leads" })).toBeVisible();
  await quickNav.getByRole("button", { name: "Remove Leads from quick links" }).click();
  await expect(quickNav.getByRole("link")).toHaveCount(4);
  const nav = page.getByRole("navigation").first();
  for (const label of ["Agents", "Org chart", "Tasks", "Routines", "Watchers", "Leads", "Approvals", "Activity", "Knowledge", "Skills", "Budget", "Settings"]) {
    await (await navLink(page, label)).click();
    await expect(page.locator("main h1").first()).toBeVisible();
    await page.waitForTimeout(400); // let the page's data requests finish (errors would land in the console)
  }
  await expect(page.getByText(/AI engine/).first()).toBeVisible(); // Settings sections render
  // Settings → Plugins: every connection in one list, each opens its settings in a side panel.
  await page.getByRole("tab", { name: "Plugins" }).click();
  const available = page.getByRole("region", { name: "Available" });
  await expect(available.getByRole("button", { name: /Telegram/ })).toBeVisible();
  await available.getByRole("button", { name: /Telegram/ }).click();
  await expect(page.getByRole("dialog").getByText("Telegram", { exact: true }).first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/26-plugins-telegram.png` });
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Apps", exact: true }).click();
  await expect(page.getByRole("button", { name: /Telegram/ })).toHaveCount(0);
  await page.getByRole("button", { name: "All", exact: true }).click();
  await page.getByLabel("Search plugins").fill("slack");
  await expect(page.getByRole("button", { name: /Slack/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Discord/ })).toHaveCount(0);
  await page.screenshot({ path: `${SHOTS}/27-plugins.png` });
  await page.getByLabel("Search plugins").fill("");
  const plugins = page.getByRole("tabpanel", { name: "Plugins" });
  for (const name of ["WhatsApp", "Telegram", "Slack", "Discord"]) {
    await expect(plugins.getByRole("button", { name: new RegExp(name) })).toBeVisible();
  }
  await page.getByRole("tab", { name: "General" }).click();
  await expect(plugins).toBeHidden();

  await nav.getByRole("link", { name: "Agents", exact: true }).first().click();
  await page.getByRole("link", { name: /Chief/ }).first().click();
  for (const tab of ["Overview", "Instructions", "Tools", "Memory", "Work & progress", "Runs", "Quality", "History", "Chat"]) {
    await page.getByRole("tab", { name: tab, exact: true }).click();
    await expect(page.getByRole("tab", { name: tab, exact: true })).toHaveAttribute("aria-selected", "true");
    await page.waitForTimeout(300);
  }
  await page.getByRole("tab", { name: "Memory", exact: true }).click();
  await expect(page.getByRole("tabpanel").getByLabel("From your feedback").first()).toBeVisible();
  await page.getByRole("tab", { name: "Runs", exact: true }).click();
  await page.getByRole("tabpanel").getByRole("listitem").first().getByRole("button").click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Timeline")).toBeVisible();
  await expect(dialog.getByRole("list", { name: "Run timeline" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/23-run-timeline.png` });
});

test("chat projects: create a project, chat inside it, pin, move, search, archive", async ({ page }) => {
  test.setTimeout(90_000);
  await login(page);
  const side = page.locator("aside").first();

  // New project with an icon and instructions.
  await side.getByRole("button", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill("Diamond outreach");
  await dialog.getByRole("radio", { name: "Icon 💎" }).click();
  await dialog.getByLabel("Instructions").fill("Keep every answer to one line.");
  await dialog.getByRole("button", { name: "Create project" }).click();
  const projects = side.getByLabel("Projects");
  await expect(projects.getByRole("link", { name: /Diamond outreach/ })).toBeVisible();

  // Project page → new chat inside it: the agent receives the project's instructions.
  await projects.getByRole("link", { name: /Diamond outreach/ }).click();
  await expect(page.getByRole("heading", { name: /Diamond outreach/ })).toBeVisible();
  await expect(page.getByText("Keep every answer to one line.")).toBeVisible();
  await page.locator("main").getByRole("link", { name: "New chat" }).click();
  await expect(page.getByText(/New chat in/)).toBeVisible();
  await page.getByPlaceholder(/Message (the )?Chief/).fill("Give me a slogan");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator("main").getByText(/Following the 💎 Diamond outreach project rules/)).toBeVisible();
  await expect(page.locator("main").getByRole("link", { name: /Diamond outreach \// })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/24-project-chat.png` });

  // A normal chat: pin it, then move it into the project from its menu.
  await page.getByRole("link", { name: /New chat/ }).first().click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
  await page.getByPlaceholder(/Message (the )?Chief/).fill("Plan the week");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator("main").getByRole("cell", { name: "Textile leads" })).toBeVisible();
  await expect(page).toHaveURL(/\/c\/\d+$/);
  const chatId = page.url().split("/").pop();
  const row = side.locator(`a[href="/c/${chatId}"]`).first();
  await expect(row).toBeVisible();
  const title = (await row.innerText()).trim();
  // Both test chats get the same fake title, so open the menu of this exact row.
  const options = () =>
    side
      .locator(`a[href="/c/${chatId}"]`)
      .first()
      .locator("xpath=..")
      .getByRole("button", { name: `Options for ${title}` });
  await options().click();
  await page.getByRole("menuitem", { name: "Pin" }).click();
  await expect(side.getByText("Pinned", { exact: true })).toBeVisible();
  await options().click();
  await page.getByRole("menuitem", { name: "Move to project" }).click();
  await page.getByRole("menuitem", { name: /Diamond outreach/ }).click();
  await expect(page.getByText(/Moved to “Diamond outreach”/)).toBeVisible();

  // Search finds chats by their message text.
  await side.getByLabel("Search chats").fill("slogan");
  await expect(side.getByLabel("Search results").getByRole("link")).toHaveCount(1);
  await side.getByLabel("Clear search").click();

  // Archive and restore.
  await options().click();
  await page.getByRole("menuitem", { name: "Archive" }).click();
  await expect(side.locator(`a[href="/c/${chatId}"]`)).toHaveCount(0);
  await side.getByRole("button", { name: "Archived chats" }).click();
  await page.getByRole("dialog").getByRole("button", { name: `Restore ${title}` }).click();
  await page.keyboard.press("Escape");
  await expect(side.locator(`a[href="/c/${chatId}"]`).first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/25-sidebar-projects.png` });
});

test("connected apps: add an app, see its page, remove it", async ({ page }) => {
  await login(page);
  await page.goto("/settings#plugins");
  await expect(page.getByRole("tab", { name: "Plugins", selected: true })).toBeVisible();
  await page.getByRole("button", { name: "Add app" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("App address").fill("https://crmmcp.example.test/mcp");
  await expect(dialog.getByLabel("Name", { exact: true })).toHaveValue("Crm"); // filled in from the address
  await dialog.getByLabel("Name", { exact: true }).fill("Sales CRM");
  await dialog.getByRole("button", { name: "Connect" }).click();
  // The address isn't a real server: the page says so plainly instead of pretending it's connected.
  await expect(page.getByRole("heading", { name: "Sales CRM" })).toBeVisible();
  await expect(page.getByText("It didn’t connect.")).toBeVisible();
  await expect(page.getByRole("region", { name: "What agents can do" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/28-app-page.png`, fullPage: true });
  await page.getByRole("button", { name: "Remove Sales CRM" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Remove" }).click();
  await expect(page).toHaveURL(/\/settings#plugins$/);
  await expect(page.getByRole("tab", { name: "Plugins", selected: true })).toBeVisible();
});
