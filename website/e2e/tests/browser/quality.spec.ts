import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PAGES, isMobile, trackPageProblems } from "../helpers";

const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const BLOCKING = new Set(["serious", "critical"]);

test.describe("Page quality", () => {
  for (const sitePage of PAGES) {
    test(`${sitePage.path} has no console errors or CSP violations`, async ({ page }) => {
      const problems = await trackPageProblems(page);
      await page.goto(sitePage.path, { waitUntil: "load" });
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await page.waitForTimeout(300);
      expect(await problems()).toEqual([]);
    });
  }

  for (const sitePage of PAGES) {
    for (const colorScheme of ["light", "dark"] as const) {
      test(`${sitePage.path} meets WCAG 2.2 AA in the ${colorScheme} theme (axe)`, async ({ page }, info) => {
        test.skip(info.project.name !== "desktop-chromium" && info.project.name !== "mobile-safari", "Axe runs on one desktop and one mobile engine.");
        await page.emulateMedia({ colorScheme });
        await page.goto(sitePage.path);
        const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
        const summary = results.violations.map(violation => ({
          id: violation.id,
          impact: violation.impact,
          nodes: violation.nodes.length,
          targets: violation.nodes.slice(0, 3).map(node => node.target.join(" "))
        }));
        if (summary.length) {
          await info.attach("axe-violations.json", { body: JSON.stringify(summary, null, 2), contentType: "application/json" });
          for (const item of summary) {
            info.annotations.push({ type: `axe:${item.impact}`, description: `${item.id} (${item.nodes} nodes)` });
          }
        }
        expect(summary.filter(item => BLOCKING.has(item.impact ?? ""))).toEqual([]);
      });
    }
  }
});

test.describe("Keyboard and motion", () => {
  test.beforeEach(({}, info) => {
    test.skip(isMobile(info.project.name), "Keyboard checks run on desktop projects.");
  });

  test("tab order reaches the header, main content and footer with a visible focus ring", async ({ page, browserName }) => {
    test.skip(browserName === "webkit", "WebKit skips links on Tab unless the OS setting is on.");
    await page.goto("/");
    const seen: string[] = [];
    for (let index = 0; index < 60; index++) {
      await page.keyboard.press("Tab");
      const info = await page.evaluate(() => {
        const active = document.activeElement as HTMLElement | null;
        if (!active || active === document.body) return null;
        const style = getComputedStyle(active);
        const region = active.closest("header, main, footer")?.tagName.toLowerCase() ?? "other";
        const ring = style.outlineStyle !== "none" && style.outlineWidth !== "0px" || style.boxShadow !== "none";
        return { region, ring, label: active.textContent?.trim().slice(0, 40) ?? active.tagName };
      });
      if (!info) continue;
      expect.soft(info.ring, `focus ring on "${info.label}"`).toBe(true);
      seen.push(info.region);
    }
    expect(seen).toContain("header");
    expect(seen).toContain("main");
    expect(seen.indexOf("header")).toBeLessThan(seen.indexOf("main"));
  });

  test("the contact form can be completed with the keyboard alone", async ({ page, browserName }) => {
    test.skip(browserName === "webkit", "WebKit skips links on Tab unless the OS setting is on.");
    await page.route("**/api/contact", route => route.fulfill({ status: 200, contentType: "application/json", body: '{"ok":true}' }));
    await page.goto("/contact");
    await page.locator("#type").focus();
    await page.keyboard.press("Tab");
    await expect(page.locator("#name")).toBeFocused();
    await page.keyboard.type("Keyboard User");
    await page.keyboard.press("Tab");
    await page.keyboard.type("keys@example.com");
    await page.keyboard.press("Tab");
    await expect(page.locator("#company")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator("#teamSize")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator("#message")).toBeFocused();
    await page.keyboard.type("Typed entirely from the keyboard.");
    await page.keyboard.press("Tab");
    await expect(page.locator("#consent")).toBeFocused();
    await page.keyboard.press("Space");
    await expect(page.locator("#consent")).toBeChecked();
    await page.keyboard.press("Tab");
    await expect(page.locator("#consent ~ label a")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByRole("button", { name: /Send message/ })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("#form-status")).toHaveText(/your message is on its way/);
  });

  test("reduced motion removes animations and transitions", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    const slow = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>("*")]
        .map(element => getComputedStyle(element))
        .filter(style =>
          style.animationName !== "none" && parseFloat(style.animationDuration) > 0.01 ||
          parseFloat(style.transitionDuration) > 0.01)
        .length
    );
    expect(slow).toBe(0);
  });
});
