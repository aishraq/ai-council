import { expect, test, type Page } from "@playwright/test";

// End-to-end checks of the real interface against the fake CLIs. The fakes reply
// "Hello from fake Claude." / "Hello from fake GPT.", and special prompts make them report
// what they received (REPORT, FOLDERREPORT) so we can see context reaching both models.

const composer = (page: Page) => page.getByRole("textbox", { name: "Message input" });
const sidebar = (page: Page) => page.getByRole("navigation", { name: "Conversations" });
const replies = (page: Page) => page.locator('[data-role="assistant"]');

async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await composer(page).press("Enter");
}

async function newChat(page: Page) {
  await sidebar(page).getByRole("button", { name: "New chat" }).click();
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(composer(page)).toBeVisible();
});

test("a message gets a labelled reply from each model and appears in the sidebar", async ({ page }) => {
  await newChat(page);
  await send(page, "Ideas for a small garden");

  await expect(replies(page)).toHaveCount(2);
  await expect(replies(page).nth(0)).toContainText("Claude");
  await expect(replies(page).nth(0)).toContainText("Hello from fake Claude.");
  await expect(replies(page).nth(1)).toContainText("GPT");
  await expect(replies(page).nth(1)).toContainText("Hello from fake GPT.");
  await expect(sidebar(page).getByRole("button", { name: "Ideas for a small garden", exact: true })).toBeVisible();
});

test("@claude sends to Claude only", async ({ page }) => {
  await newChat(page);
  await send(page, "@claude just you please");
  await expect(replies(page)).toHaveCount(1);
  await expect(replies(page).first()).toContainText("Hello from fake Claude.");
});

test("debate mode runs six labelled statements", async ({ page }) => {
  await newChat(page);
  await page.getByRole("button", { name: /^Mode:/ }).click();
  await page.getByRole("menuitemradio", { name: /Debate/ }).click();
  await send(page, "Should cities ban cars?");

  await expect(replies(page)).toHaveCount(6);
  await expect(replies(page).nth(0)).toContainText("Opening · for");
  await expect(replies(page).nth(5)).toContainText("Closing · against");

  // back to chat mode for the other tests (the mode is remembered)
  await page.getByRole("button", { name: /^Mode:/ }).click();
  await page.getByRole("menuitemradio", { name: /Chat/ }).click();
});

test("a file attached in the composer reaches both models", async ({ page }) => {
  await newChat(page);
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Add Attachment" }).click();
  await (await chooser).setFiles({ name: "plan.md", mimeType: "text/markdown", buffer: Buffer.from("# Plan\nOpen in May") });
  await expect(page.getByLabel(/plan\.md/)).toBeVisible();

  await send(page, "REPORT");
  await expect(replies(page)).toHaveCount(2);
  await expect(replies(page).nth(0)).toContainText("images=0 attachments=1");
  await expect(replies(page).nth(1)).toContainText("images=0 attachments=1");
});

test("a folder's instructions and files reach both models in its chats", async ({ page }) => {
  // Opening a folder page once crashed the app with an endless re-render (React error 185).
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  await sidebar(page).getByRole("button", { name: "New folder" }).click();
  const name = page.getByLabel("Folder name");
  await expect(name).toBeVisible();
  await name.fill("Bakery");
  await name.press("Enter");
  await page.getByPlaceholder(/For example/).fill("We are opening in Fremantle.");
  await page.getByPlaceholder(/For example/).blur();
  await expect(page.getByText("Saved")).toBeVisible();

  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /Add files/ }).click();
  await (await chooser).setFiles({ name: "budget.md", mimeType: "text/markdown", buffer: Buffer.from("Oven: $14,500") });
  await expect(page.getByText("budget.md", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "New chat in this folder" }).click();
  await send(page, "FOLDERREPORT");
  await expect(replies(page)).toHaveCount(2);
  await expect(replies(page).nth(0)).toContainText("instructions=True files=1 images=0");
  await expect(replies(page).nth(1)).toContainText("instructions=True files=1 images=0");

  // the chat sits under the folder, and the header shows where we are
  await expect(page.locator("header")).toContainText("Bakery");
  expect(errors).toEqual([]);

  // deleting the folder (from its sidebar menu) keeps the chat
  await sidebar(page).getByRole("button", { name: "Bakery", exact: true }).hover();
  await sidebar(page).getByRole("button", { name: "Options for Bakery" }).click();
  await page.getByRole("menuitem", { name: /Delete folder/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete folder" }).click();
  await expect(sidebar(page).getByRole("button", { name: "Bakery", exact: true })).toHaveCount(0);
  await expect(sidebar(page).getByRole("button", { name: "FOLDERREPORT", exact: true })).toBeVisible();
});

test("continue in a new chat carries over a summary and links back", async ({ page }) => {
  await newChat(page);
  await send(page, "Something worth summarising");
  await expect(replies(page)).toHaveCount(2);

  await page.getByRole("button", { name: /Continue in a new chat/ }).click();
  await expect(page.locator("header")).toContainText("(continued)");
  await expect(replies(page)).toHaveCount(1);
  await expect(replies(page).first()).toContainText("Summary of earlier chat");
  await expect(replies(page).first()).toContainText("Claude summary of 1 user messages");

  await page.getByRole("button", { name: "Open the original chat" }).click();
  await expect(page.locator("header")).not.toContainText("(continued)");
  await expect(replies(page)).toHaveCount(2);
});

test("the health check runs from the app and passes", async ({ page }) => {
  await page.getByRole("button", { name: "Health check" }).click();
  await page.getByRole("button", { name: "Run check" }).click();
  await expect(page.getByText("All checks passed")).toBeVisible({ timeout: 20_000 });
});

test("on a narrow window the sidebar stays out of the way", async ({ page }) => {
  // The sidebar once stayed open over the chat after narrowing the window, cutting it off.
  await page.setViewportSize({ width: 700, height: 800 });
  const aside = page.locator("aside");
  await expect.poll(async () => (await aside.boundingBox())?.x ?? 0).toBeLessThan(-100);

  const box = await composer(page).boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(700);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  await page.getByRole("button", { name: "Toggle sidebar" }).click();
  await expect.poll(async () => (await aside.boundingBox())?.x ?? -999).toBeGreaterThanOrEqual(0);
  await sidebar(page).getByRole("button", { name: "Ideas for a small garden", exact: true }).click();
  await expect.poll(async () => (await aside.boundingBox())?.x ?? 0).toBeLessThan(-100);
});

test("research mode writes a brief, then runs and reports when started", async ({ page }) => {
  await newChat(page);
  await page.getByRole("button", { name: /^Mode:/ }).click();
  await page.getByRole("menuitemradio", { name: /Research/ }).click();
  await send(page, "How big is the oat milk market?");

  // The brief is shown open, without its machine-readable plan, with a Start button.
  await expect(replies(page)).toHaveCount(1);
  await expect(replies(page).first()).toContainText("Research brief");
  await expect(replies(page).first()).toContainText("Claude brief: four sub-questions.");
  await expect(replies(page).first()).not.toContainText("research-plan");
  await page.getByRole("button", { name: "Start research" }).click();

  await expect(page.getByText("Research started")).toBeVisible();
  const report = replies(page).last();
  await expect(report).toContainText("Research report", { timeout: 20_000 });
  await expect(report).toContainText("Claude report on 4 findings and 2 checks");
  await expect(report).toContainText("How this was researched.");
  // The working notes stay collapsed, with their web counts in the header.
  const q1 = replies(page).filter({ hasText: "Findings · Q1" });
  await expect(q1).toContainText("6 searches · 4 pages");
  await expect(q1).not.toContainText("finding for Q1");
  await expect(page.getByRole("button", { name: "Start research" })).toHaveCount(0);

  await page.getByRole("button", { name: /^Mode:/ }).click();
  await page.getByRole("menuitemradio", { name: /Chat/ }).click();
});
