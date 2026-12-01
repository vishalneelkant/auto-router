import { expect, test } from "@playwright/test";
import { isMobile, PAGES } from "../helpers";

const BRAND_SUFFIX = " | Auto Router";

const NAV = [
  { label: "Features", path: "/features", h1: /Every route, explained/ },
  { label: "Savings report", path: "/savings-report", h1: /The receipts/ },
  { label: "Case studies", path: "/case-studies", h1: /Results you can check/ },
  { label: "Blog", path: "/blog", h1: /Notes from the router/ }
];

test.describe("Navigation", () => {
  test("every page loads with one matching h1, a title and a footer", async ({ page }) => {
    for (const site of PAGES) {
      const response = await page.goto(site.path);
      expect(response?.status(), site.path).toBe(200);
      await expect(page.locator("h1"), site.path).toHaveCount(1);
      await expect(page.locator("h1"), site.path).toHaveText(site.h1);
      // Titles carry the " | Auto Router" suffix unless that would push them past 70 characters.
      const title = await page.title();
      expect(title.length, site.path).toBeGreaterThan(0);
      if (!title.includes("Auto Router")) expect(title.length + BRAND_SUFFIX.length, site.path).toBeGreaterThan(70);
      await expect(page.locator("footer").last(), site.path).toBeVisible();
    }
  });

  test("primary navigation reaches each section and marks the current page", async ({ page }, info) => {
    test.skip(isMobile(info.project.name), "Desktop navigation is hidden on small screens.");
    await page.goto("/");
    const nav = page.getByRole("navigation", { name: "Primary" });
    await expect(nav).toBeVisible();
    for (const item of NAV) {
      await nav.getByRole("link", { name: item.label, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`${item.path}$`));
      await expect(page.locator("h1")).toHaveText(item.h1);
      await expect(nav.getByRole("link", { name: item.label, exact: true })).toHaveAttribute("aria-current", "page");
    }
    await nav.getByRole("link", { name: "FAQ", exact: true }).click();
    await expect(page).toHaveURL(/\/#faq$/);
    await expect(page.locator("#faq-title")).toBeInViewport();
  });

  test("mobile menu opens, navigates and closes", async ({ page }, info) => {
    test.skip(!isMobile(info.project.name), "The menu button only shows on small screens.");
    await page.goto("/");
    await expect(page.getByRole("navigation", { name: "Primary" })).toBeHidden();
    const menu = page.locator("summary[aria-label='Menu']");
    await expect(menu).toBeVisible();
    const mobileNav = page.getByRole("navigation", { name: "Mobile" });
    await expect(mobileNav).toBeHidden();

    await menu.click();
    await expect(mobileNav).toBeVisible();
    await expect(mobileNav.getByRole("link", { name: "Request a demo" })).toBeVisible();
    await menu.click();
    await expect(mobileNav).toBeHidden();

    for (const item of NAV) {
      await menu.click();
      await mobileNav.getByRole("link", { name: item.label, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`${item.path}$`));
      await expect(page.locator("h1")).toHaveText(item.h1);
    }
  });

  test("header calls to action lead to install and demo request", async ({ page }, info) => {
    const openHeaderLink = async (name: string) => {
      if (isMobile(info.project.name)) {
        await page.locator("summary[aria-label='Menu']").click();
        await page.getByRole("navigation", { name: "Mobile" }).getByRole("link", { name }).click();
      } else {
        await page.locator(".header-cta").getByRole("link", { name }).click();
      }
    };

    await page.goto("/features");
    await openHeaderLink("Request a demo");
    await expect(page).toHaveURL(/\/contact\?type=demo$/);
    await expect(page.locator("#type")).toHaveValue("demo");

    await page.goto("/features");
    await openHeaderLink("Install");
    await expect(page).toHaveURL(/\/#get-started$/);
    await expect(page.locator("#install-title")).toBeInViewport();
  });

  test("logo returns home", async ({ page }) => {
    await page.goto("/blog");
    await page.getByRole("banner").getByRole("link", { name: "Auto Router home" }).click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator("h1")).toHaveText(/Route the bulk/);
  });

  test("every footer link resolves", async ({ page, request }) => {
    await page.goto("/");
    const footer = page.locator("footer").last();
    const hrefs = await footer.locator("a[href]").evaluateAll(links => links.map(link => link.getAttribute("href") ?? ""));
    expect(hrefs.length).toBeGreaterThanOrEqual(12);
    for (const href of new Set(hrefs)) {
      if (!href.startsWith("/")) continue;
      const response = await request.get(href);
      expect(response.status(), href).toBe(200);
    }
    // The RSS feed is linked twice (icon and text), so check the first match of each label.
    for (const label of ["Features", "Blog", "Security", "Privacy", "Accessibility", "Support", "RSS feed"]) {
      await expect(footer.getByRole("link", { name: label, exact: true }).first()).toBeVisible();
    }
  });

  test("unknown URLs show the 404 page with a way back", async ({ page }) => {
    const response = await page.goto("/this-page-does-not-exist");
    expect(response?.status()).toBe(404);
    await expect(page.locator("h1")).toHaveText(/No route found/);
    await expect(page.locator("meta[name=robots]")).toHaveAttribute("content", /noindex/);
    await page.locator("main").getByRole("link").first().click();
    await expect(page).not.toHaveURL(/this-page-does-not-exist/);
  });

  test("skip link moves focus to the main content", async ({ page, browserName }, info) => {
    test.skip(isMobile(info.project.name), "No keyboard on touch devices.");
    test.skip(browserName === "webkit", "Safari only tabs to links when 'Press Tab to highlight each item' is on.");
    await page.goto("/features");
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to main content" });
    await expect(skip).toBeFocused();
    await expect(skip).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(page.locator("main#main")).toBeFocused();
  });
});
