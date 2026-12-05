import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const MIRA_TOKEN = process.env.E2E_MIRA_TOKEN ?? "";
const SAM_TOKEN = process.env.E2E_SAM_TOKEN ?? "";
const LEE_TOKEN = process.env.E2E_LEE_TOKEN ?? "";
const KIM_TOKEN = process.env.E2E_KIM_TOKEN ?? "";
const SCREENSHOT_DIR = process.env.E2E_SCREENSHOT_DIR || "";

async function maybeCapture(page: Page, filename: string): Promise<void> {
  if (!SCREENSHOT_DIR) return;
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, filename), fullPage: true });
}

async function assertNoHorizontalOverflow(page: Page): Promise<void> {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

async function signInInNewContext(
  browser: {
    newContext: (opts?: { viewport?: { width: number; height: number } }) => Promise<BrowserContext>;
  },
  token: string,
  expectedName: string,
  viewport = { width: 1440, height: 900 },
): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport });
  const page = await context.newPage();
  await page.goto("/");
  await page.getByLabel("Bearer token").fill(token);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.locator("aside.sidebar").getByText(expectedName, { exact: true }),
  ).toBeVisible();
  const storage = await page.evaluate(() => ({
    local: window.localStorage.length,
    hasSessionToken: Boolean(window.sessionStorage.getItem("leaveflow.session.token")),
  }));
  expect(storage).toEqual({ local: 0, hasSessionToken: true });
  return { context, page };
}

test("responsive layouts (390/768/1440) and complete employee/manager/HR workflows", async ({
  browser,
  request,
}) => {
  expect(MIRA_TOKEN).toBeTruthy();
  expect(SAM_TOKEN).toBeTruthy();
  expect(LEE_TOKEN).toBeTruthy();
  expect(KIM_TOKEN).toBeTruthy();

  // 1. Health, Docs, OpenAPI
  expect((await request.get("/health/live")).status()).toBe(200);
  const readyResp = await request.get("/health/ready");
  expect(readyResp.status()).toBe(200);
  expect((await readyResp.json()).alembic_version).toBe("0003_agent_tables");
  expect((await request.get("/docs")).status()).toBe(200);
  expect((await request.get("/openapi.json")).status()).toBe(200);

  // 2. HR (Kim) adds a holiday in Holidays destination
  const kimSession = await signInInNewContext(browser, KIM_TOKEN, "Kim");
  const kimPage = kimSession.page;
  await kimPage.getByRole("button", { name: "Holidays" }).click();
  await expect(kimPage.getByRole("heading", { name: "Holidays" })).toBeVisible();
  await kimPage.getByRole("button", { name: "Add holiday" }).click();
  const holidayDialog = kimPage.getByRole("dialog", { name: "Add holiday" });
  await holidayDialog.getByLabel("Date").fill("2027-03-19");
  await holidayDialog.getByLabel("Holiday name").fill("Spring Founders Holiday");
  await holidayDialog
    .getByRole("button", { name: "Add holiday", exact: true })
    .click();
  await expect(kimPage.locator("table").getByText("19 Mar 2027")).toBeVisible();
  await expect(kimPage.locator("table").getByText("Spring Founders Holiday")).toBeVisible();
  await assertNoHorizontalOverflow(kimPage);

  // 3. Employee (Mira) opens My leave (1440px), sees empty history, submits 15-19 Jan 2027
  const miraSession = await signInInNewContext(browser, MIRA_TOKEN, "Mira");
  const miraPage = miraSession.page;
  await expect(miraPage.getByRole("heading", { name: "My leave" })).toBeVisible();
  await expect(miraPage.getByLabel("Reporting manager")).toContainText("Reporting manager: Sam");
  await expect(miraPage.getByText("19 Mar 2027 · Spring Founders Holiday")).toBeVisible();
  await expect(
    miraPage.getByText("You have not submitted any leave requests yet."),
  ).toBeVisible();

  await miraPage.getByLabel("Year").selectOption("2027");
  const miraAnnualCard = miraPage.getByLabel("Annual Leave balance");
  await expect(miraAnnualCard).toContainText("5 of 5 days remaining");

  await miraPage.locator(".page-header").getByRole("button", { name: "Request leave" }).click();
  const reqDialog = miraPage.getByRole("dialog", { name: "Request leave" });
  await reqDialog.getByLabel("Start date").fill("2027-01-15");
  await reqDialog.getByLabel("End date").fill("2027-01-19");
  await reqDialog.getByLabel("Reason (optional)").fill("Winter break");
  await reqDialog.getByRole("button", { name: "Submit request" }).click();

  await expect(
    miraPage.getByText(
      "Submitted Annual Leave for 15–19 Jan 2027 — 2 working days (Pending). Your balance updates only when your direct manager approves.",
    ),
  ).toBeVisible();
  await expect(miraAnnualCard).toContainText("5 of 5 days remaining");
  await assertNoHorizontalOverflow(miraPage);

  // Scrolling main content keeps the left sidebar pinned at top=0 and full height
  await miraPage.evaluate(() => {
    const main = document.querySelector("main.main-content");
    if (main) main.scrollTop = 400;
  });
  const sidebarRect = await miraPage.locator("aside.sidebar").evaluate((el) => {
    const rect = el.getBoundingClientRect();
    return { top: rect.top, height: rect.height };
  });
  expect(sidebarRect.top).toBe(0);
  expect(sidebarRect.height).toBe(900);

  await maybeCapture(miraPage, "mira-desktop-1440.png");

  // 4. Unrelated manager (Lee) sees empty queue and gets 403 on approve
  const leeSession = await signInInNewContext(browser, LEE_TOKEN, "Lee");
  const leePage = leeSession.page;
  await expect(
    leePage.getByText("No pending requests await your decision."),
  ).toBeVisible();
  const denied = await leePage.request.post("/v1/leave-requests/1/approve", {
    headers: { Authorization: `Bearer ${LEE_TOKEN}` },
  });
  expect(denied.status()).toBe(403);
  await leeSession.context.close();

  // 5. Direct manager (Sam) reviews at 768px tablet, confirms approval, and verifies 3 of 5 remaining
  const samSession = await signInInNewContext(browser, SAM_TOKEN, "Sam", {
    width: 768,
    height: 1024,
  });
  const samPage = samSession.page;
  await expect(samPage.getByRole("heading", { name: "Team approvals" })).toBeVisible();
  const samRow = samPage.locator(".mobile-request-card", {
    hasText: "15–19 Jan 2027",
  });
  await expect(samRow).toContainText("Mira");
  await expect(samRow).toContainText("2 working days");
  await expect(samRow).toContainText("Pending");
  await assertNoHorizontalOverflow(samPage);
  await maybeCapture(samPage, "sam-tablet-768.png");

  await samRow.getByRole("button", { name: "Approve" }).click();
  const approveConfirm = samPage.getByRole("dialog", { name: "Approve leave request" });
  await expect(
    approveConfirm.getByText("Approve Mira's 2 working days, 15–19 Jan 2027?"),
  ).toBeVisible();
  await approveConfirm.getByRole("button", { name: "Approve", exact: true }).click();

  await expect(
    samPage.getByText("Approved Mira's 2 working days (15–19 Jan 2027)."),
  ).toBeVisible();
  await samPage.getByRole("tab", { name: "Decided requests" }).click();
  await expect(
    samPage.locator(".mobile-request-card", { hasText: "15–19 Jan 2027" }),
  ).toContainText("Approved");
  await expect(samPage.getByLabel("Annual Leave balance")).toContainText(
    "3 of 5 days remaining",
  );

  // Repeated approval fails with 409 and does not deduct again
  const repeatApprove = await samPage.request.post("/v1/leave-requests/1/approve", {
    headers: { Authorization: `Bearer ${SAM_TOKEN}` },
  });
  expect(repeatApprove.status()).toBe(409);

  // Reload Sam's page to confirm session persistence
  await samPage.reload();
  await expect(samPage.getByRole("heading", { name: "Team approvals" })).toBeVisible();
  await samSession.context.close();

  // 6. Mira at 390px mobile: reload keeps session, sees Approved + 3 of 5 remaining, cancels future request
  await miraPage.setViewportSize({ width: 390, height: 844 });
  await miraPage.reload();
  await expect(miraPage.locator(".mobile-page-title")).toHaveText("My leave");
  await miraPage.getByLabel("Year").selectOption("2027");
  await expect(miraAnnualCard).toContainText("3 of 5 days remaining");
  await expect(
    miraPage.locator(".mobile-request-card", { hasText: "15–19 Jan 2027" }),
  ).toContainText("Approved");
  await assertNoHorizontalOverflow(miraPage);
  await maybeCapture(miraPage, "mira-mobile-390.png");

  // Open and close mobile drawer with Escape
  await miraPage.getByRole("button", { name: "Open navigation menu" }).click();
  await expect(miraPage.getByRole("dialog", { name: "Navigation menu" })).toBeVisible();
  await miraPage.keyboard.press("Escape");
  await expect(
    miraPage.getByRole("dialog", { name: "Navigation menu" }),
  ).toBeHidden();

  // Submit and cancel eligible future request (5-6 Apr 2027)
  await miraPage.locator(".page-header").getByRole("button", { name: "Request leave" }).click();
  await reqDialog.getByLabel("Start date").fill("2027-04-05");
  await reqDialog.getByLabel("End date").fill("2027-04-06");
  await reqDialog.getByLabel("Reason (optional)").fill("Spring errands");
  await reqDialog.getByRole("button", { name: "Submit request" }).click();
  await expect(
    miraPage.getByText("Submitted Annual Leave for 5–6 Apr 2027 — 2 working days (Pending)."),
  ).toBeVisible();

  const futureCard = miraPage.locator(".mobile-request-card", {
    hasText: "5–6 Apr 2027",
  });
  await futureCard.getByRole("button", { name: "Cancel" }).click();
  const cancelConfirm = miraPage.getByRole("dialog", { name: "Cancel leave request" });
  await expect(
    cancelConfirm.getByText(
      "Cancel your Annual Leave request for 5–6 Apr 2027 (2 working days)?",
    ),
  ).toBeVisible();
  await cancelConfirm
    .getByRole("button", { name: "Confirm cancellation", exact: true })
    .click();
  await expect(futureCard).toContainText("Cancelled");
  await expect(miraAnnualCard).toContainText("3 of 5 days remaining");

  // Filter empty vs no-match distinction
  await miraPage.getByLabel("Status").selectOption("REJECTED");
  await expect(
    miraPage.getByText("No leave requests match the current filters."),
  ).toBeVisible();
  await miraSession.context.close();

  // 7. HR updates a holiday (2027-01-19) and verifies Mira's approved request retains 2 working days
  await kimPage.getByRole("button", { name: "Add holiday" }).click();
  await holidayDialog.getByLabel("Date").fill("2027-01-19");
  await holidayDialog.getByLabel("Holiday name").fill("Mid-Jan Day");
  await holidayDialog
    .getByRole("button", { name: "Add holiday", exact: true })
    .click();
  await expect(
    kimPage.locator("table").getByText("Mid-Jan Day"),
  ).toBeVisible();

  await kimPage.getByRole("button", { name: "All leave requests" }).click();
  await expect(kimPage.getByRole("heading", { name: "All leave requests" })).toBeVisible();
  const orgRegion = kimPage.getByRole("region", { name: "Organization requests" });
  await orgRegion.getByLabel("Employee").selectOption({ label: "Mira" });
  await orgRegion.getByLabel("Status").selectOption("APPROVED");
  const hrRow = orgRegion.locator("tr", { hasText: "15–19 Jan 2027" });
  await expect(hrRow).toContainText("2 working days");
  await hrRow.getByRole("button", { name: "Details" }).click();
  const hrDetail = kimPage.getByRole("dialog", { name: /Leave request · 15–19 Jan 2027/ });
  await expect(hrDetail).toContainText("2 working days");
  await hrDetail.getByRole("button", { name: "Close", exact: true }).click();
  // Filter stays preserved after closing detail
  await expect(orgRegion.getByLabel("Status")).toHaveValue("APPROVED");
  await maybeCapture(kimPage, "hr-all-requests-1440.png");

  // Sign out clears sessionStorage
  await kimPage.locator("aside.sidebar").getByRole("button", { name: "Sign out" }).click();
  await expect(kimPage.getByRole("heading", { name: "Sign in with demo token" })).toBeVisible();
  expect(await kimPage.evaluate(() => window.sessionStorage.length)).toBe(0);
  await kimSession.context.close();
});
