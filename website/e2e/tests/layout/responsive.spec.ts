import { expect, test } from "@playwright/test";
import { PAGES } from "../helpers";

// Common phone, tablet and desktop widths, starting at the WCAG 1.4.10 reflow width.
const WIDTHS = [320, 375, 768, 1024, 1440];

for (const width of WIDTHS) {
  test.describe(`${width}px wide`, () => {
    test.use({ viewport: { width, height: 900 } });

    for (const sitePage of PAGES) {
      test(`${sitePage.path} fits without horizontal scrolling`, async ({ page }, testInfo) => {
        await page.goto(sitePage.path);
        await page.evaluate(() => document.fonts.ready);

        const layout = await page.evaluate(() => {
          const viewport = document.documentElement.clientWidth;
          // Elements inside a horizontal scroller (code blocks, tables) may overflow it by design,
          // and the contents of a closed <details> (the mobile menu) are not rendered.
          const insideScroller = (element: Element) => {
            if (element.closest("details:not([open])") && !element.closest("summary")) return true;
            for (let node = element.parentElement; node; node = node.parentElement) {
              const overflowX = getComputedStyle(node).overflowX;
              if (overflowX === "auto" || overflowX === "scroll" || overflowX === "hidden") return true;
            }
            return false;
          };
          const offenders = [...document.querySelectorAll("body *")]
            .filter(element => {
              const rect = element.getBoundingClientRect();
              return rect.width > 0 && rect.right > viewport + 1 && !insideScroller(element);
            })
            .slice(0, 5)
            .map(element => `${element.tagName.toLowerCase()}.${element.className} right=${Math.round(element.getBoundingClientRect().right)}`);
          return { viewport, scrollWidth: document.documentElement.scrollWidth, offenders };
        });

        expect(layout.scrollWidth, layout.offenders.join("\n")).toBeLessThanOrEqual(layout.viewport);
        expect(layout.offenders).toEqual([]);

        if (sitePage.path === "/" || sitePage.path === "/contact") {
          await testInfo.attach(`${sitePage.path === "/" ? "home" : "contact"}-${width}`, {
            body: await page.screenshot({ fullPage: true }),
            contentType: "image/png"
          });
        }
      });
    }

    test("navigation is reachable at this width", async ({ page }) => {
      await page.goto("/");
      const header = page.getByRole("banner");
      const menu = header.locator("summary[aria-label='Menu']");
      if (await menu.isVisible()) {
        await menu.click();
        await expect(header.locator("details")).toHaveAttribute("open", "");
        await expect(header.getByRole("navigation", { name: "Mobile" }).getByRole("link", { name: "Features", exact: true })).toBeVisible();
      } else {
        await expect(header.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Features", exact: true })).toBeVisible();
      }
    });
  });
}

test.describe("Text resize", () => {
  test.use({ viewport: { width: 1280, height: 900 } });

  test("200% text zoom keeps content readable without horizontal scrolling (WCAG 1.4.4)", async ({ page }) => {
    for (const path of ["/", "/features", "/contact", "/blog/deterministic-routing"]) {
      await page.goto(path);
      // CSSOM changes are allowed by the strict CSP (an injected <style> element would not be).
      await page.evaluate(() => {
        document.documentElement.style.fontSize = "200%";
      });
      const fits = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
      expect(fits, path).toBe(true);
    }
  });
});
