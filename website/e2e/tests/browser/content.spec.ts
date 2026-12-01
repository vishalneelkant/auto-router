import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { BLOG_POSTS, CASE_STUDIES } from "../helpers";

const fixture = (name: string) => fileURLToPath(new URL(`../../fixtures/${name}`, import.meta.url));

test.describe("Savings report", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/savings-report");
  });

  test("renders the published snapshot", async ({ page }) => {
    await expect(page.locator("#refresh-status")).toHaveText(/^Loaded 750 event\(s\)/);
    await expect(page.locator("#savings")).toHaveText("820.7123 credits");
    await expect(page.locator("#savings-rate")).toHaveText("85.48%");
    await expect(page.locator("#event-count")).toHaveText("750");
    await expect(page.locator("#history-empty-state")).toBeHidden();
    expect(await page.locator("#trend rect, #trend path, #trend line").count()).toBeGreaterThan(0);
    await expect(page.locator("#refresh-button")).toBeDisabled();
  });

  test("recalculates from uploaded metrics and pricing files", async ({ page }) => {
    await page.locator("#metrics-file").setInputFiles(fixture("metrics.jsonl"));
    await expect(page.locator("#metrics-file-name")).toHaveText("metrics.jsonl");
    await expect(page.locator("#refresh-button")).toBeDisabled();
    await page.locator("#pricing-file").setInputFiles(fixture("pricing.yaml"));
    await expect(page.locator("#refresh-button")).toBeEnabled();
    await page.locator("#refresh-button").click();
    await expect(page.locator("#refresh-status")).toHaveText(/^Refreshed .*1 event\(s\) analyzed\.$/);
    await expect(page.locator("#savings")).toHaveText("9 credits");
    await expect(page.locator("#savings-rate")).toHaveText("90.00%");
    await expect(page.locator("#event-count")).toHaveText("1");
    await expect(page.locator("#source-summary")).toHaveText("Metrics: metrics.jsonl · Pricing: pricing.yaml");
  });

  test("flags an invalid pricing file as a data-quality warning", async ({ page }) => {
    await page.locator("#metrics-file").setInputFiles(fixture("metrics.jsonl"));
    await page.locator("#pricing-file").setInputFiles(fixture("pricing-invalid.yaml"));
    await page.locator("#refresh-button").click();
    await expect(page.locator("#refresh-status")).toHaveText(/1 event\(s\) analyzed\.$/);
    await expect(page.locator("#refresh-status")).not.toHaveAttribute("data-state", "success");
    await expect(page.locator("#warnings-panel")).toBeVisible();
    await expect(page.locator("#warnings")).toContainText("Tabs are not supported on line 3.");
    await expect(page.locator("#savings-rate")).toHaveText("N/A");
    await expect(page.locator("#refresh-button")).toBeEnabled();
  });
});

test.describe("Case studies", () => {
  test("index lists every study with sample labels", async ({ page }) => {
    await page.goto("/case-studies");
    const cards = page.locator("a.study");
    await expect(cards).toHaveCount(CASE_STUDIES.length);
    for (const [index, study] of CASE_STUDIES.entries()) {
      const card = cards.nth(index);
      await expect(card).toHaveAttribute("href", study.path);
      await expect(card.locator(".sample-badge")).toHaveCount(study.sample ? 1 : 0);
      expect(await card.locator(".study-metrics dd").count()).toBeGreaterThan(0);
    }
    await expect(page.locator("#quotes-title")).toBeVisible();
  });

  for (const study of CASE_STUDIES) {
    test(`${study.path} shows metrics, labelling and a way back`, async ({ page }) => {
      await page.goto(study.path);
      await expect(page.locator("dl.metrics .card").first()).toBeVisible();
      await expect(page.locator("header .sample-badge")).toHaveCount(study.sample ? 1 : 0);
      const robots = page.locator('meta[name="robots"]');
      if (study.sample) {
        await expect(robots).toHaveAttribute("content", /noindex/);
      } else {
        await expect(robots).toHaveCount(0);
      }
      await page.getByRole("link", { name: "All case studies" }).click();
      await expect(page).toHaveURL(/\/case-studies$/);
    });
  }
});

test.describe("Blog", () => {
  test("index features the newest post and lists the rest", async ({ page }) => {
    await page.goto("/blog");
    await expect(page.locator("a.featured")).toHaveAttribute("href", BLOG_POSTS[0]);
    const hrefs = await page.locator("section[aria-label='Posts'] a.card").evaluateAll(links => links.map(link => link.getAttribute("href")));
    expect(hrefs).toEqual(BLOG_POSTS);
    await expect(page.getByRole("link", { name: /Subscribe via RSS/ })).toHaveAttribute("href", "/rss.xml");
  });

  test("posts are dated newest first", async ({ page }) => {
    await page.goto("/blog");
    const dates = await page.locator("section[aria-label='Posts'] time").evaluateAll(times => times.map(time => time.getAttribute("datetime") ?? ""));
    expect(dates).toHaveLength(BLOG_POSTS.length);
    expect([...dates].sort().reverse()).toEqual(dates);
  });

  for (const post of BLOG_POSTS) {
    test(`${post} renders an article with date and body`, async ({ page }) => {
      await page.goto(post);
      const article = page.locator("article");
      await expect(article.locator("h1")).toBeVisible();
      await expect(article.locator("time").first()).toHaveAttribute("datetime", /^\d{4}-\d{2}-\d{2}T/);
      expect((await article.locator(".prose").innerText()).length).toBeGreaterThan(400);
      await page.getByRole("link", { name: "All posts" }).click();
      await expect(page).toHaveURL(/\/blog$/);
    });
  }
});

test.describe("Features and policy pages", () => {
  test("features page explains every capability with a demo call to action", async ({ page }) => {
    await page.goto("/features");
    expect(await page.locator("main h2").count()).toBeGreaterThanOrEqual(4);
    await expect(page.locator("main")).toContainText("Deterministic");
    await expect(page.locator("main a[href='/contact?type=demo']").first()).toBeVisible();
  });

  for (const path of ["/security", "/privacy", "/accessibility"]) {
    test(`${path} has substantive content and a contact route`, async ({ page }) => {
      await page.goto(path);
      expect(await page.locator("main h2").count()).toBeGreaterThanOrEqual(2);
      expect((await page.locator("main").innerText()).length).toBeGreaterThan(800);
      expect(await page.locator("main a[href^='/contact'], main a[href^='mailto:']").count()).toBeGreaterThan(0);
    });
  }
});
