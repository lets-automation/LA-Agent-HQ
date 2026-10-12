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

async function login(page: Page) {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page.getByRole("heading", { name: /good to see you/i })).toBeVisible();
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
  await page.getByRole("link", { name: "Budget" }).click();
  await expect(page.getByRole("heading", { name: "Budget" })).toBeVisible();
  await expect(page.getByText(/AI calls/)).toBeVisible();
  await expect(page.getByRole("cell", { name: "claude-opus-5-5" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/04-budget.png`, fullPage: true });

  // Dark mode + mobile layout render.
  await page.emulateMedia({ colorScheme: "dark" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/05-mobile-dark.png` });
});

test("the Chief proposes a hire, the Board approves, the agent joins the org chart", async ({ page }) => {
  await login(page);
  await page.getByRole("button", { name: /track competitor AI agencies/ }).click();
  const card = page.locator("main").getByText("Hire proposal from Chief");
  await expect(card).toBeVisible();
  await expect(page.getByRole("link", { name: "Approvals" }).getByText("1")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/06-hire-card.png` });

  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.locator("main").getByText("Approved")).toBeVisible();

  await page.getByRole("link", { name: "Org chart" }).click();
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
  await page.getByRole("link", { name: "Settings" }).click();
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
  await page.getByRole("link", { name: "Knowledge" }).click();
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
  await page.getByRole("link", { name: "Leads" }).click();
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
