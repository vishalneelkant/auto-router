import { expect, test, type Page } from "@playwright/test";
import {
  SES_FAIL_MARKER,
  expectNoEmail,
  expectOneEmail,
  fillContactForm,
  isMobile,
  uniqueToken,
  waitForMinimumFillTime,
  withContactSlot
} from "../helpers";

const SUCCESS = "Thanks — your message is on its way. We'll reply within two working days.";
const FAILURE = "We couldn't send your message. Please check the form or email us directly.";
const RATE_LIMITED = "Too many messages from your network. Please try again in a few minutes.";
const NETWORK = "Network error. Please try again, or email us directly.";

const status = (page: Page) => page.locator("#form-status");
const submit = (page: Page) => page.getByRole("button", { name: /Send message/ });

/** Submits the form through nginx, paced so the shared rate limit is never hit. */
async function submitThroughNginx(page: Page): Promise<void> {
  await withContactSlot(async () => {
    const response = page.waitForResponse(res => res.url().endsWith("/api/contact") && res.request().method() === "POST");
    await submit(page).click();
    await response;
  });
}

test.describe("Contact form", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/contact");
  });

  test("lists every enquiry type and team size", async ({ page }) => {
    await expect(page.locator("#type option")).toHaveText(["Request a demo", "Product support", "Team or enterprise rollout", "Something else"]);
    expect(await page.locator("#type option").evaluateAll(options => options.map(option => (option as HTMLOptionElement).value))).toEqual(["demo", "support", "sales", "other"]);
    expect(await page.locator("#teamSize option").allTextContents()).toEqual(["Select…", "Just me", "2–10", "11–50", "51–200", "200+"]);
    await expect(page.locator("#consent ~ label a[href='/privacy']")).toBeVisible();
    await expect(page.locator("aside a[href^='mailto:']")).toBeVisible();
  });

  test("preselects a valid ?type and ignores an unknown one", async ({ page }) => {
    await page.goto("/contact?type=support");
    await expect(page.locator("#type")).toHaveValue("support");
    await page.goto("/contact?type=sales");
    await expect(page.locator("#type")).toHaveValue("sales");
    await page.goto("/contact?type=%3Cscript%3E");
    await expect(page.locator("#type")).toHaveValue("demo");
  });

  test("an empty submit flags every required field and focuses the first", async ({ page }) => {
    let posted = false;
    page.on("request", request => {
      if (request.url().endsWith("/api/contact")) posted = true;
    });
    await submit(page).click();
    await expect(status(page)).toHaveText("Please fix the highlighted fields.");
    for (const id of ["name", "email", "message", "consent"]) {
      await expect(page.locator(`#${id}`)).toHaveAttribute("aria-invalid", "true");
      await expect(page.locator(`#${id}-error`)).toBeVisible();
    }
    await expect(page.locator("#name")).toBeFocused();
    expect(posted).toBe(false);
  });

  test("errors clear field by field as they are fixed", async ({ page }) => {
    await page.locator("#name").fill("Ada Lovelace");
    await page.locator("#email").fill("not-an-email");
    await page.locator("#message").fill("too short");
    await submit(page).click();
    await expect(page.locator("#name")).toHaveAttribute("aria-invalid", "false");
    await expect(page.locator("#name-error")).toBeHidden();
    await expect(page.locator("#email")).toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#email")).toBeFocused();
    await expect(page.locator("#message-error")).toHaveText("Please write at least 10 characters.");

    await page.locator("#email").fill("ada@example.com");
    await page.locator("#message").fill("Long enough message now.");
    await page.locator("#consent").check();
    // Intercept so this validation-only test sends nothing to nginx.
    await page.route("**/api/contact", route => route.fulfill({ status: 200, contentType: "application/json", body: '{"ok":true}' }));
    await submit(page).click();
    await expect(status(page)).toHaveText(SUCCESS);
    for (const id of ["name", "email", "message", "consent"]) {
      await expect(page.locator(`#${id}-error`)).toBeHidden();
    }
  });

  test("a valid demo request is delivered and the form resets", async ({ page }, info) => {
    const token = uniqueToken(info.project.name);
    const name = `Grace Hopper ${token}`;
    await page.goto("/contact?type=demo");
    await fillContactForm(page, {
      name,
      email: "Grace.Hopper@Example.com",
      company: "Navy Labs",
      teamSize: "11–50",
      message: `We want a walkthrough on our monorepo. ${token}`
    });
    await waitForMinimumFillTime(page);
    await submitThroughNginx(page);
    await expect(status(page)).toHaveText(SUCCESS);
    await expect(submit(page)).toBeEnabled();
    await expect(page.locator("#name")).toHaveValue("");
    await expect(page.locator("#consent")).not.toBeChecked();

    const email = await expectOneEmail(token);
    expect(email.signed).toBe(true);
    expect(email.body.Content.Simple.Subject.Data).toBe(`[auto-router.in] Demo request from ${name} (Navy Labs)`);
    expect(email.body.ReplyToAddresses).toEqual(["grace.hopper@example.com"]);
    expect(email.body.Destination.ToAddresses).toEqual(["sales@auto-router.in"]);
    expect(email.body.FromEmailAddress).toBe("Auto Router <no-reply@auto-router.in>");
    const text = email.body.Content.Simple.Body.Text.Data;
    expect(text).toContain("Team size: 11–50");
    expect(text).toContain(`We want a walkthrough on our monorepo. ${token}`);
  });

  test("a delivery failure tells the visitor and keeps their message", async ({ page }, info) => {
    const token = uniqueToken(info.project.name);
    await fillContactForm(page, {
      name: "Failing Sender",
      email: "fail@example.com",
      message: `Please fail this one: ${SES_FAIL_MARKER} ${token}`
    });
    await waitForMinimumFillTime(page);
    await submitThroughNginx(page);
    await expect(status(page)).toHaveText(FAILURE);
    await expect(page.locator("#message")).toHaveValue(new RegExp(token));
    await expect(submit(page)).toBeEnabled();
    await expectNoEmail(token);
  });

  test("a submission faster than a human can type is silently discarded", async ({ page }, info) => {
    const token = uniqueToken(info.project.name);
    await fillContactForm(page, { name: "Speedy Bot", email: "bot@example.com", message: `Buy now ${token}` });
    await submitThroughNginx(page);
    await expect(status(page)).toHaveText(SUCCESS);
    await expectNoEmail(token);
  });

  test("shows the right message for server rejections, rate limits and network errors", async ({ page }) => {
    await fillContactForm(page, { name: "Ada", email: "ada@example.com", message: "Mocked responses only." });
    const outcomes: Array<[() => Promise<void>, string]> = [
      [() => page.route("**/api/contact", route => route.fulfill({ status: 400, contentType: "application/json", body: '{"ok":false,"error":"invalid_fields","fields":["startedAt","website"]}' })), FAILURE],
      [() => page.route("**/api/contact", route => route.fulfill({ status: 429, contentType: "text/html", body: "<p>slow down</p>" })), RATE_LIMITED],
      [() => page.route("**/api/contact", route => route.abort("connectionrefused")), NETWORK]
    ];
    for (const [mock, expected] of outcomes) {
      await page.unrouteAll();
      await mock();
      await submit(page).click();
      await expect(status(page)).toHaveText(expected);
      await expect(submit(page)).toBeEnabled();
      await expect(page.locator("#name")).toHaveValue("Ada");
    }
  });

  test("fields the server rejects are highlighted and the first is focused", async ({ page }) => {
    await fillContactForm(page, { name: "Ada", email: "ada@example.com", company: "Acme", message: "Mocked server rejection." });
    await page.route("**/api/contact", route =>
      route.fulfill({ status: 400, contentType: "application/json", body: '{"ok":false,"error":"invalid_fields","fields":["email","company"]}' })
    );
    await submit(page).click();
    await expect(status(page)).toHaveText("Please fix the highlighted fields.");
    await expect(page.locator("#email")).toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#email-error")).toBeVisible();
    await expect(page.locator("#company")).toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#email")).toBeFocused();
    await expect(page.locator("#name")).not.toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#company")).toHaveValue("Acme");

    await page.unrouteAll();
    await page.route("**/api/contact", route => route.fulfill({ status: 200, contentType: "application/json", body: '{"ok":true}' }));
    await submit(page).click();
    await expect(status(page)).toHaveText(SUCCESS);
    await expect(page.locator("#company")).not.toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#email-error")).toBeHidden();
  });

  test("the submit button is disabled while sending", async ({ page }) => {
    await fillContactForm(page, { name: "Ada", email: "ada@example.com", message: "Slow network check." });
    let release: () => void = () => undefined;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/api/contact", async route => {
      await held;
      await route.fulfill({ status: 200, contentType: "application/json", body: '{"ok":true}' });
    });
    await submit(page).click();
    await expect(status(page)).toHaveText("Sending…");
    await expect(submit(page)).toBeDisabled();
    release();
    await expect(status(page)).toHaveText(SUCCESS);
  });

  test("status messages are announced to assistive technology", async ({ page }) => {
    await expect(status(page)).toHaveAttribute("role", "status");
    await expect(status(page)).toHaveAttribute("aria-live", "polite");
    await expect(page.locator("#website")).not.toBeInViewport();
    await expect(page.locator(".trap")).toHaveAttribute("aria-hidden", "true");
  });
});

test.describe("Contact form without JavaScript", () => {
  test.use({ javaScriptEnabled: false });

  test.beforeEach(({}, info) => {
    test.skip(isMobile(info.project.name), "Covered by the desktop projects.");
  });

  test("a valid post lands on the thanks page and is delivered", async ({ page }, info) => {
    const token = uniqueToken(`nojs-${info.project.name}`);
    await page.goto("/contact");
    await fillContactForm(page, { type: "support", name: `No Script ${token}`, email: "nojs@example.com", message: `Plain HTML form post. ${token}` });
    await withContactSlot(async () => {
      await Promise.all([page.waitForURL(/\/contact\/thanks\/?$/), submit(page).click()]);
    });
    await expect(page.locator("h1")).toHaveText(/message received/);
    const email = await expectOneEmail(token);
    expect(email.body.Content.Simple.Subject.Data).toBe(`[auto-router.in] Product support from No Script ${token}`);
  });

  test("an invalid post lands on the error page with a way back", async ({ page }) => {
    await page.goto("/contact");
    await page.locator("#name").fill("No Script");
    await withContactSlot(async () => {
      await Promise.all([page.waitForURL(/\/contact\/error\/?$/), submit(page).click()]);
    });
    await expect(page.locator("h1")).toHaveText(/wasn't sent/);
    await page.getByRole("link", { name: /Back to the form/ }).click();
    await expect(page).toHaveURL(/\/contact\/?$/);
  });
});
