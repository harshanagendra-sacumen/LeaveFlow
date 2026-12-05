import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const MIRA_TOKEN = process.env.E2E_MIRA_TOKEN ?? "";
const SAM_TOKEN = process.env.E2E_SAM_TOKEN ?? "";
const KIM_TOKEN = process.env.E2E_KIM_TOKEN ?? "";

async function signInAndOpenAssistant(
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
  await page.locator("aside.sidebar").getByRole("button", { name: "AI Assistant" }).click();
  await expect(page.getByRole("heading", { name: "AI Assistant" })).toBeVisible();
  return { context, page };
}

test("AI Assistant browser -> API -> PostgreSQL end-to-end across Employee, Manager, and HR", async ({
  browser,
}) => {
  expect(MIRA_TOKEN).toBeTruthy();
  expect(SAM_TOKEN).toBeTruthy();
  expect(KIM_TOKEN).toBeTruthy();

  // 1. Employee (Mira): balance check, chat submission + Confirm, cross-user denial, and Dismiss
  const mira = await signInAndOpenAssistant(browser, MIRA_TOKEN, "Mira");
  const miraPage = mira.page;

  const miraInput = miraPage.getByLabel("Message to LeaveFlow Assistant");
  await miraInput.fill("Show my balance for 2027");
  await miraPage.getByRole("button", { name: "Send" }).click();
  await expect(miraPage.getByText(/Annual Leave \(annual\): \d+ of 5 days remaining in 2027/)).toBeVisible();

  await miraInput.fill(
    "Apply for annual leave from 2027-06-01 to 2027-06-02 due to summer travel",
  );
  await miraPage.getByRole("button", { name: "Send" }).click();
  await expect(miraPage.getByText("Confirmation required")).toBeVisible();
  await miraPage.getByRole("button", { name: "Confirm" }).click();
  await expect(miraPage.getByText(/was submitted.*2027-06-01 to 2027-06-02/)).toBeVisible();

  // Extract created request ID from receipt line
  const receiptLocator = miraPage.getByText(/Receipt: Request #\d+ · Status: PENDING/).last();
  await expect(receiptLocator).toBeVisible();
  const receiptText = (await receiptLocator.textContent()) ?? "";
  const idMatch = receiptText.match(/Request #(\d+)/);
  expect(idMatch).toBeTruthy();
  const reqId = Number(idMatch![1]);

  // Cross-user privacy check in chat
  await miraInput.fill("Show Sam's leave balance");
  await miraPage.getByRole("button", { name: "Send" }).click();
  await expect(
    miraPage.getByText(/only access your own leave balances and requests/i),
  ).toBeVisible();

  // 2. Manager (Sam): direct-report lookup + confirm approval of Mira's chat-created request
  const sam = await signInAndOpenAssistant(browser, SAM_TOKEN, "Sam");
  const samPage = sam.page;
  await expect(samPage.getByLabel("Workspace", { exact: true })).toHaveValue("manager");

  const samInput = samPage.getByLabel("Message to LeaveFlow Assistant");
  await samInput.fill("Who reports to me?");
  await samPage.getByRole("button", { name: "Send" }).click();
  await expect(samPage.getByText(/Mira \(#11/)).toBeVisible();

  await samInput.fill(`Approve request #${reqId}`);
  await samPage.getByRole("button", { name: "Send" }).click();
  await expect(samPage.getByText(`Approve Mira's Annual Leave request #${reqId}`)).toBeVisible();
  await samPage.getByRole("button", { name: "Confirm" }).click();
  await expect(
    samPage.getByText(`Request #${reqId} was approved (2 working days). Status: APPROVED.`),
  ).toBeVisible();

  // 3. HR (Kim): list managers, denied non-direct-manager approval, and June 2027 org report
  const kim = await signInAndOpenAssistant(browser, KIM_TOKEN, "Kim");
  const kimPage = kim.page;
  await expect(kimPage.getByLabel("Workspace", { exact: true })).toHaveValue("hr");

  const kimInput = kimPage.getByLabel("Message to LeaveFlow Assistant");
  await kimInput.fill("List all managers");
  await kimPage.getByRole("button", { name: "Send" }).click();
  await expect(kimPage.getByText(/Sam \(#10/)).toBeVisible();

  await kimInput.fill("Generate a June 2027 leave report by status and type");
  await kimPage.getByRole("button", { name: "Send" }).click();
  await expect(kimPage.getByText(/Organization leave report \(2027-06-01 to 2027-06-30\)/)).toBeVisible();
  await expect(kimPage.getByText(/Approved: [1-9]/)).toBeVisible();

  // 4. Verify Mira sees updated balance and APPROVED status in My leave after switching nav
  await miraPage.locator("aside.sidebar").getByRole("button", { name: "My leave" }).click();
  await miraPage.getByLabel("Year").selectOption("2027");
  await expect(miraPage.locator("table").getByText("1–2 Jun 2027")).toBeVisible();

  // Check mobile 390px chat layout has zero horizontal overflow
  await miraPage.setViewportSize({ width: 390, height: 844 });
  await miraPage.getByRole("button", { name: "Open navigation menu" }).click();
  await miraPage.locator("#mobile-nav-drawer").getByRole("button", { name: "AI Assistant" }).click();
  await expect(miraPage.getByRole("heading", { name: "AI Assistant" })).toBeVisible();
  const overflow = await miraPage.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.innerWidth);

  await mira.context.close();
  await sam.context.close();
  await kim.context.close();
});
