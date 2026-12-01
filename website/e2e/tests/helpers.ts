import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, type Page } from "@playwright/test";

export const SES_MOCK_URL = `http://127.0.0.1:${process.env.SES_MOCK_PORT ?? 4566}`;
export const API_URL = `http://127.0.0.1:${process.env.API_PORT ?? 3001}`;
export const ORIGIN = process.env.E2E_BASE_URL ?? "https://localhost:8443";
export const CANONICAL_ORIGIN = "https://auto-router.in";
/** Any message containing this marker makes the SES mock answer 500. */
export const SES_FAIL_MARKER = "SES-FAIL";
/** The API discards submissions made sooner than this after the page loaded. */
export const MIN_FILL_MS = 3_000;

export interface SitePage {
  path: string;
  h1: RegExp;
  indexable: boolean;
}

export const PAGES: SitePage[] = [
  { path: "/", h1: /Route the bulk/, indexable: true },
  { path: "/features", h1: /Every route, explained/, indexable: true },
  { path: "/savings-report", h1: /The receipts, not the pitch/, indexable: true },
  { path: "/case-studies", h1: /Results you can check/, indexable: true },
  { path: "/case-studies/internal-usage", h1: /Seven weeks of real routing/, indexable: true },
  { path: "/case-studies/sample-data-infra", h1: /data infrastructure group/, indexable: false },
  { path: "/case-studies/sample-fintech", h1: /fintech platform team/, indexable: false },
  { path: "/blog", h1: /Notes from the router/, indexable: true },
  { path: "/blog/cost-of-full-file-reads", h1: /hidden cost of full-file reads/, indexable: true },
  { path: "/blog/deterministic-routing", h1: /deterministic routing beats a classifier/, indexable: true },
  { path: "/blog/savings-dashboard-0-3-3", h1: /browser-only savings dashboard/, indexable: true },
  { path: "/contact", h1: /Let's talk routing/, indexable: true },
  { path: "/contact/thanks", h1: /message received/, indexable: false },
  { path: "/contact/error", h1: /wasn't sent/, indexable: false },
  { path: "/security", h1: /Security/, indexable: true },
  { path: "/privacy", h1: /Privacy/, indexable: true },
  { path: "/accessibility", h1: /Accessibility/, indexable: true }
];

export const BLOG_POSTS = [
  "/blog/cost-of-full-file-reads",
  "/blog/deterministic-routing",
  "/blog/savings-dashboard-0-3-3"
];

export const CASE_STUDIES = [
  { path: "/case-studies/internal-usage", sample: false },
  { path: "/case-studies/sample-fintech", sample: true },
  { path: "/case-studies/sample-data-infra", sample: true }
];

export function uniqueToken(label: string): string {
  return `e2e-${label}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export interface StoredEmail {
  messageId: string;
  signed: boolean;
  body: {
    FromEmailAddress: string;
    Destination: { ToAddresses: string[] };
    ReplyToAddresses: string[];
    Content: { Simple: { Subject: { Data: string }; Body: { Text: { Data: string } } } };
  };
}

export async function listEmails(): Promise<StoredEmail[]> {
  const response = await fetch(`${SES_MOCK_URL}/__emails`);
  return (await response.json()) as StoredEmail[];
}

/** Emails whose subject or body contains the token. */
export async function emailsContaining(token: string): Promise<StoredEmail[]> {
  return (await listEmails()).filter(email => JSON.stringify(email.body).includes(token));
}

/** Waits for exactly one email containing the token and returns it. */
export async function expectOneEmail(token: string): Promise<StoredEmail> {
  await expect.poll(async () => (await emailsContaining(token)).length, { timeout: 10_000 }).toBe(1);
  return (await emailsContaining(token))[0];
}

/** Asserts that no email containing the token arrives within a short grace period. */
export async function expectNoEmail(token: string): Promise<void> {
  await new Promise(resolve => setTimeout(resolve, 1_500));
  expect(await emailsContaining(token)).toHaveLength(0);
}

// nginx allows 10 contact requests a minute per client address (burst 5), and every
// worker shares one address. Requests that go through nginx take a slot here so they
// stay at least one refill interval apart, across all parallel workers.
const SLOT_DIR = join(tmpdir(), "auto-router-e2e");
const LOCK = join(SLOT_DIR, "contact.lock");
const LAST = join(SLOT_DIR, "contact.last");
const REFILL_MS = 6_200;
const STALE_LOCK_MS = 60_000;

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

async function acquireLock(): Promise<void> {
  await mkdir(SLOT_DIR, { recursive: true });
  const started = Date.now();
  for (;;) {
    try {
      await mkdir(LOCK);
      return;
    } catch {
      if (Date.now() - started > STALE_LOCK_MS) {
        await rm(LOCK, { recursive: true, force: true });
      }
      await sleep(100);
    }
  }
}

export async function resetContactSlots(): Promise<void> {
  await rm(SLOT_DIR, { recursive: true, force: true });
}

/** Runs `send` (one request to nginx's /api/contact) without tripping the nginx rate limit. */
export async function withContactSlot<T>(send: () => Promise<T>): Promise<T> {
  await acquireLock();
  try {
    const last = Number(await readFile(LAST, "utf8").catch(() => "0"));
    const wait = last + REFILL_MS - Date.now();
    if (wait > 0) await sleep(wait);
    try {
      return await send();
    } finally {
      await writeFile(LAST, String(Date.now()));
    }
  } finally {
    await rm(LOCK, { recursive: true, force: true });
  }
}

export interface ContactValues {
  type?: string;
  name: string;
  email: string;
  company?: string;
  teamSize?: string;
  message: string;
  consent?: boolean;
}

export async function fillContactForm(page: Page, values: ContactValues): Promise<void> {
  if (values.type) await page.locator("#type").selectOption(values.type);
  await page.locator("#name").fill(values.name);
  await page.locator("#email").fill(values.email);
  if (values.company !== undefined) await page.locator("#company").fill(values.company);
  if (values.teamSize) await page.locator("#teamSize").selectOption(values.teamSize);
  await page.locator("#message").fill(values.message);
  if (values.consent !== false) await page.locator("#consent").check();
}

/** Waits until the API's anti-bot time trap would accept a submission from this page. */
export async function waitForMinimumFillTime(page: Page): Promise<void> {
  const startedAt = Number(await page.locator("#startedAt").inputValue());
  const elapsed = startedAt > 0 ? Date.now() - startedAt : 0;
  if (elapsed < MIN_FILL_MS + 250) await page.waitForTimeout(MIN_FILL_MS + 250 - elapsed);
}

/** Collects console errors, uncaught exceptions and CSP violations for a page. */
export async function trackPageProblems(page: Page): Promise<() => Promise<string[]>> {
  const problems: string[] = [];
  page.on("console", message => {
    if (message.type() === "error") problems.push(`console: ${message.text()}`);
  });
  page.on("pageerror", error => problems.push(`pageerror: ${error.message}`));
  await page.addInitScript(() => {
    const store: string[] = [];
    (window as unknown as { __cspViolations: string[] }).__cspViolations = store;
    document.addEventListener("securitypolicyviolation", event => {
      store.push(`${event.violatedDirective} blocked ${event.blockedURI || "inline"}`);
    });
  });
  return async () => {
    const csp = await page
      .evaluate(() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? [])
      .catch(() => []);
    return [...problems, ...csp.map(item => `csp: ${item}`)];
  };
}

export function isMobile(projectName: string): boolean {
  return projectName.startsWith("mobile-");
}
