import { expect, test } from "@playwright/test";
import { BLOG_POSTS, isMobile } from "../helpers";

test.describe("Home page", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
  });

  test("hero states the value proposition with both calls to action", async ({ page }) => {
    const hero = page.locator("section.hero");
    await expect(hero.locator("h1")).toHaveText(/Route the bulk.\s*Keep the judgment./);
    await expect(hero.locator(".hero-lede")).toContainText("GitHub Copilot CLI and Claude Code");
    await expect(hero.getByRole("link", { name: /Request a demo/ })).toHaveAttribute("href", "/contact?type=demo");
    await expect(hero.getByRole("link", { name: /Install in 30 seconds/ })).toHaveAttribute("href", "#get-started");
    await expect(hero.locator(".hero-stats dd").first()).toHaveText("85%");
    await expect(hero.locator(".hero-footnote")).toContainText("Estimates");
    await hero.getByRole("link", { name: /Install in 30 seconds/ }).click();
    await expect(page).toHaveURL(/#get-started$/);
    await expect(page.locator("#install-title")).toBeInViewport();
  });

  test("hero badge opens the release post", async ({ page }) => {
    await page.locator("a.hero-badge").click();
    await expect(page).toHaveURL(/\/blog\/savings-dashboard-0-3-3$/);
  });

  test("all marketing sections are present in order", async ({ page }) => {
    const ids = await page.locator("main > section[id]").evaluateAll(sections => sections.map(section => section.id));
    expect(ids).toEqual(["problem", "how-it-works", "features", "why", "evidence", "customers", "trust", "get-started", "news", "faq"]);
    for (const id of ids) {
      await expect(page.locator(`#${id} h2`).first()).toBeVisible();
    }
  });

  test("evidence section links to the report and case study", async ({ page }) => {
    const evidence = page.locator("#evidence");
    await expect(evidence).toContainText("Not a billing statement");
    await evidence.getByRole("link", { name: /Open the interactive report/ }).click();
    await expect(page).toHaveURL(/\/savings-report$/);
  });

  test("testimonials and sample case studies are clearly labelled", async ({ page }) => {
    const customers = page.locator("#customers");
    await expect(customers).toContainText("Quotes marked “Sample” are illustrative placeholders");
    const quotes = customers.locator("blockquote, figure");
    expect(await quotes.count()).toBeGreaterThanOrEqual(4);
    const cards = customers.locator("a.case-card");
    await expect(cards).toHaveCount(3);
    await expect(cards.nth(0).locator(".sample-badge")).toHaveCount(0);
    await expect(cards.nth(1).locator(".sample-badge")).toHaveText("Sample");
    await expect(cards.nth(2).locator(".sample-badge")).toHaveText("Sample");
    await cards.nth(0).click();
    await expect(page).toHaveURL(/\/case-studies\/internal-usage$/);
  });

  test("install section offers both hosts with copyable commands", async ({ page, context, browserName }) => {
    const install = page.locator("#get-started");
    await expect(install).toContainText("copilot plugin install vishalneelkant/auto-router");
    await expect(install).toContainText(
      "claude plugin marketplace add https://github.com/vishalneelkant/auto-router.git"
    );
    await expect(install).toContainText("claude plugin install auto-router@auto-router-marketplace --scope user");
    await expect(install).not.toContainText("teradata");
    const copyButtons = install.locator(".copy-btn");
    expect(await copyButtons.count()).toBeGreaterThanOrEqual(3);

    const hasClipboard = await page.evaluate(() => Boolean(navigator.clipboard));
    if (!hasClipboard) {
      await expect(copyButtons.first()).toBeHidden();
      return;
    }
    await expect(copyButtons.first()).toBeVisible();
    test.skip(browserName !== "chromium", "Only Chromium lets tests grant clipboard access.");
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await copyButtons.first().click();
    await expect(copyButtons.first().locator(".copy-label")).toHaveText("Copied");
    await expect(page.locator(".copy-status")).toHaveText("Command copied to clipboard.");
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    expect(copied).toBe("copilot plugin install vishalneelkant/auto-router");
    await expect(copyButtons.first().locator(".copy-label")).toHaveText("Copy", { timeout: 5_000 });
  });

  test("blog teaser lists the three latest posts, newest first", async ({ page }) => {
    const cards = page.locator("#news a.post-card");
    await expect(cards).toHaveCount(3);
    const hrefs = await cards.evaluateAll(links => links.map(link => link.getAttribute("href")));
    expect(hrefs).toEqual(BLOG_POSTS);
    await page.locator("#news").getByRole("link", { name: /All posts/ }).click();
    await expect(page).toHaveURL(/\/blog$/);
  });

  test("FAQ answers expand and collapse", async ({ page }) => {
    const items = page.locator("#faq details.faq-item");
    await expect(items).toHaveCount(10);
    const first = items.first();
    await expect(first.locator(".faq-answer")).toBeHidden();
    await first.locator("summary").click();
    await expect(first).toHaveAttribute("open", "");
    await expect(first.locator(".faq-answer")).toBeVisible();
    await first.locator("summary").click();
    await expect(first.locator(".faq-answer")).toBeHidden();
    await expect(page.locator("#faq").getByRole("link", { name: "Contact support" })).toHaveAttribute("href", "/contact?type=support");
  });

  test("FAQ works from the keyboard", async ({ page }, info) => {
    test.skip(isMobile(info.project.name), "No keyboard on touch devices.");
    const summary = page.locator("#faq details.faq-item summary").nth(1);
    await summary.focus();
    await expect(summary).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("#faq details.faq-item").nth(1)).toHaveAttribute("open", "");
    await page.keyboard.press("Space");
    await expect(page.locator("#faq details.faq-item").nth(1)).not.toHaveAttribute("open", "");
  });

  test("closing call-to-action band links to demo and install", async ({ page }) => {
    const band = page.locator("main section").last();
    await expect(band.getByRole("link", { name: "Request a demo" })).toHaveAttribute("href", "/contact?type=demo");
    await expect(band.getByRole("link", { name: "Install now" })).toHaveAttribute("href", "/#get-started");
  });
});
