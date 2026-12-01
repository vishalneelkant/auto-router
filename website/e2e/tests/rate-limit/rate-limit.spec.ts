import { execFileSync } from "node:child_process";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { ORIGIN, fillContactForm, resetContactSlots } from "../helpers";

// These tests stop the API container and exhaust nginx's contact rate limit, so they run
// serially and after every other project (see playwright.config.ts).
test.describe.configure({ mode: "serial" });

const API_CONTAINER = process.env.E2E_API_CONTAINER ?? "auto-router-e2e-api-1";
const FAILURE = "We couldn't send your message. Please check the form or email us directly.";
const RATE_LIMITED = "Too many messages from your network. Please try again in a few minutes.";
/** nginx: rate=10r/m (one token every 6 s), burst=5. */
const REFILL_MS = 6_000;
const FORM_BODY = "type=demo&name=Ada&email=ada%40example.com&message=Rate+limit+check&consent=yes";

const docker = (...args: string[]) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

/** A no-JS form post: the browser follows redirects and renders whatever HTML comes back. */
const postForm = (request: APIRequestContext) =>
  request.post("/api/contact", {
    headers: { "Content-Type": "application/x-www-form-urlencoded", Origin: ORIGIN },
    data: FORM_BODY,
    maxRedirects: 0
  });

async function waitForApi(request: APIRequestContext): Promise<void> {
  await expect
    .poll(async () => (await request.get("/api/health").catch(() => null))?.status(), { timeout: 60_000, intervals: [1_000] })
    .toBe(200);
}

test.describe("Contact API outage", () => {
  test.beforeAll(async ({ request }) => {
    await waitForApi(request);
    // Let earlier projects' contact requests drain out of the nginx bucket.
    await new Promise(resolve => setTimeout(resolve, REFILL_MS * 2));
    docker("stop", API_CONTAINER);
  });

  test.afterAll(async ({ request }) => {
    docker("start", API_CONTAINER);
    await waitForApi(request);
  });

  test("a no-JS visitor sees the friendly error page, not a raw gateway error", async ({ request }) => {
    const response = await postForm(request);
    expect(response.status()).toBeGreaterThanOrEqual(500);
    expect(response.headers()["content-type"]).toContain("text/html");
    const html = await response.text();
    expect(html).toContain("wasn't sent");
    expect(html).not.toMatch(/<center>nginx<\/center>|Bad Gateway/i);
    expect(response.headers()["strict-transport-security"]).toBeTruthy();
    expect(response.headers()["content-security-policy"]).toBeTruthy();
  });

  test("a JS visitor is told the message was not sent and keeps their text", async ({ page }) => {
    await page.goto("/contact");
    await fillContactForm(page, { name: "Ada", email: "ada@example.com", message: "Sent while the API is down." });
    await page.getByRole("button", { name: /Send message/ }).click();
    await expect(page.locator("#form-status")).toHaveText(FAILURE);
    await expect(page.locator("#message")).toHaveValue("Sent while the API is down.");
  });

  test("the health endpoint reports the outage", async ({ request }) => {
    expect((await request.get("/api/health")).status()).toBeGreaterThanOrEqual(500);
  });
});

test.describe("Contact rate limit", () => {
  test.beforeAll(async () => {
    await resetContactSlots();
    await new Promise(resolve => setTimeout(resolve, REFILL_MS * 6));
  });

  test("a burst beyond the limit gets 429 with the friendly error page", async ({ request }) => {
    // Invalid JSON keeps accepted requests from sending mail; only nginx's verdict matters.
    const responses = await Promise.all(
      Array.from({ length: 15 }, () =>
        request.post("/api/contact", {
          headers: { "Content-Type": "application/json", Accept: "application/json", Origin: ORIGIN },
          data: "{",
          maxRedirects: 0
        })
      )
    );
    const statuses = responses.map(response => response.status());
    const limited = responses.filter(response => response.status() === 429);
    // burst=5 plus the token in hand: at most 6 get through, the rest are rejected.
    expect(statuses.filter(status => status !== 429).length).toBeLessThanOrEqual(6);
    expect(limited.length).toBeGreaterThanOrEqual(9);
    const html = await limited[0].text();
    expect(limited[0].headers()["content-type"]).toContain("text/html");
    expect(html).toContain("wasn't sent");
    expect(limited[0].headers()["strict-transport-security"]).toBeTruthy();
  });

  test("the contact form tells a rate-limited visitor to wait", async ({ page }) => {
    await page.goto("/contact");
    await fillContactForm(page, { name: "Ada", email: "ada@example.com", message: "Sent while rate limited." });
    await page.getByRole("button", { name: /Send message/ }).click();
    await expect(page.locator("#form-status")).toHaveText(RATE_LIMITED);
    await expect(page.locator("#message")).toHaveValue("Sent while rate limited.");
  });

  test("the rest of the site is not rate limited", async ({ request }) => {
    for (const path of ["/", "/contact", "/api/health"]) {
      expect((await request.get(path)).status(), path).toBe(200);
    }
  });

  test("the limit recovers once a token refills", async ({ request }) => {
    await new Promise(resolve => setTimeout(resolve, REFILL_MS + 1_000));
    const response = await request.post("/api/contact", {
      headers: { "Content-Type": "application/json", Accept: "application/json", Origin: ORIGIN },
      data: "{"
    });
    expect(response.status()).toBe(400);
    expect(await response.json()).toMatchObject({ error: "invalid_json" });
  });
});
