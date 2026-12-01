import { expect, test, type Page } from "@playwright/test";
import { BLOG_POSTS, CANONICAL_ORIGIN, PAGES } from "../helpers";

interface HeadData {
  lang: string;
  title: string;
  description: string | null;
  canonical: string | null;
  robots: string | null;
  meta: Record<string, string>;
  jsonLd: string[];
  h1Count: number;
  imagesWithoutAlt: string[];
}

async function readHead(page: Page, path: string): Promise<HeadData> {
  const response = await page.goto(path);
  expect(response?.status(), path).toBe(200);
  return page.evaluate(() => {
    const attr = (selector: string, name: string) => document.querySelector(selector)?.getAttribute(name) ?? null;
    const meta: Record<string, string> = {};
    for (const element of document.querySelectorAll("meta[property], meta[name]")) {
      const key = element.getAttribute("property") ?? element.getAttribute("name") ?? "";
      if (!(key in meta)) meta[key] = element.getAttribute("content") ?? "";
    }
    return {
      lang: document.documentElement.lang,
      title: document.title,
      description: attr('meta[name="description"]', "content"),
      canonical: attr('link[rel="canonical"]', "href"),
      robots: attr('meta[name="robots"]', "content"),
      meta,
      jsonLd: [...document.querySelectorAll('script[type="application/ld+json"]')].map(script => script.textContent ?? ""),
      h1Count: document.querySelectorAll("h1").length,
      imagesWithoutAlt: [...document.querySelectorAll("img:not([alt])")].map(image => image.getAttribute("src") ?? "?")
    };
  });
}

function canonicalFor(path: string): string {
  return path === "/" ? `${CANONICAL_ORIGIN}/` : `${CANONICAL_ORIGIN}${path}`;
}

test.describe("Per-page metadata", () => {
  const titles = new Map<string, string>();
  const descriptions = new Map<string, string>();

  for (const sitePage of PAGES) {
    test(`${sitePage.path} has complete, consistent metadata`, async ({ page }) => {
      const head = await readHead(page, sitePage.path);
      const canonical = canonicalFor(sitePage.path);

      expect(head.lang).toBe("en");
      expect(head.h1Count).toBe(1);
      expect(head.title.trim().length).toBeGreaterThan(10);
      expect(head.title.length, head.title).toBeLessThanOrEqual(70);
      expect(head.meta["og:site_name"]).toBe("Auto Router");
      expect(head.description, "meta description").not.toBeNull();
      expect(head.description!.length, head.description!).toBeGreaterThanOrEqual(50);
      expect(head.description!.length, head.description!).toBeLessThanOrEqual(160);
      expect(head.canonical).toBe(canonical);
      expect(head.robots).toBe(sitePage.indexable ? null : "noindex, follow");

      expect(head.meta["og:title"]).toBe(head.title);
      expect(head.meta["og:description"]).toBe(head.description);
      expect(head.meta["og:url"]).toBe(canonical);
      expect(head.meta["og:image"]).toMatch(new RegExp(`^${CANONICAL_ORIGIN}/.+\\.png$`));
      expect(head.meta["og:image:alt"]).toBeTruthy();
      const isArticle = /^\/(blog|case-studies)\/./.test(sitePage.path);
      expect(head.meta["og:type"]).toBe(isArticle ? "article" : "website");
      expect(head.meta["twitter:card"]).toBe("summary_large_image");
      expect(head.meta["twitter:title"]).toBe(head.title);
      expect(head.meta["twitter:image"]).toBe(head.meta["og:image"]);
      expect(head.meta.viewport).toBe("width=device-width, initial-scale=1");

      expect(head.jsonLd.length).toBeGreaterThan(0);
      for (const raw of head.jsonLd) {
        const data = JSON.parse(raw) as Record<string, unknown>;
        expect(data["@context"]).toBe("https://schema.org");
        expect(data["@type"]).toBeTruthy();
      }
      expect(head.imagesWithoutAlt).toEqual([]);

      // Share images must exist locally at the path the absolute URL names.
      const image = await page.request.get(new URL(head.meta["og:image"]).pathname);
      expect(image.status()).toBe(200);
      expect(image.headers()["content-type"]).toBe("image/png");

      titles.set(sitePage.path, head.title);
      descriptions.set(sitePage.path, head.description!);
    });
  }

  test("titles and descriptions are unique across pages", async ({ page }) => {
    for (const sitePage of PAGES) {
      if (titles.has(sitePage.path)) continue;
      const head = await readHead(page, sitePage.path);
      titles.set(sitePage.path, head.title);
      descriptions.set(sitePage.path, head.description ?? "");
    }
    const duplicates = (values: Map<string, string>) =>
      [...values.values()].filter((value, index, all) => all.indexOf(value) !== index);
    expect(duplicates(titles)).toEqual([]);
    expect(duplicates(descriptions)).toEqual([]);
  });
});

test.describe("Structured data", () => {
  async function types(page: Page, path: string): Promise<Array<Record<string, unknown>>> {
    const head = await readHead(page, path);
    return head.jsonLd.map(raw => JSON.parse(raw) as Record<string, unknown>);
  }

  test("home declares the organisation, website and an FAQ matching the visible questions", async ({ page }) => {
    const data = await types(page, "/");
    expect(data.map(item => item["@type"])).toEqual(expect.arrayContaining(["Organization", "WebSite", "FAQPage"]));
    const faq = data.find(item => item["@type"] === "FAQPage") as { mainEntity: Array<{ name: string }> };
    const visible = await page.locator("#faq details summary").allInnerTexts();
    expect(faq.mainEntity.map(entry => entry.name.trim())).toEqual(visible.map(text => text.trim()));
  });

  for (const path of BLOG_POSTS) {
    test(`${path} declares an article with a breadcrumb`, async ({ page }) => {
      const data = await types(page, path);
      const article = data.find(item => item["@type"] === "BlogPosting" || item["@type"] === "Article");
      expect(article, "BlogPosting").toBeTruthy();
      expect(article!.headline).toBe((await page.locator("h1").innerText()).trim());
      expect(String(article!.datePublished)).toMatch(/^\d{4}-\d{2}-\d{2}/);
      expect(await page.locator('meta[property="article:published_time"]').getAttribute("content")).toBeTruthy();
      const breadcrumb = data.find(item => item["@type"] === "BreadcrumbList") as { itemListElement: Array<{ item?: string }> };
      expect(breadcrumb.itemListElement.at(-1)?.item ?? `${CANONICAL_ORIGIN}${path}`).toBe(`${CANONICAL_ORIGIN}${path}`);
    });
  }
});

test.describe("Crawler files", () => {
  test("robots.txt allows the site, hides the API and form results, and names the sitemap", async ({ request }) => {
    const response = await request.get("/robots.txt");
    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toMatch(/^text\/plain/);
    const body = await response.text();
    expect(body).toMatch(/^User-agent: \*$/m);
    expect(body).toMatch(/^Allow: \/$/m);
    for (const path of ["/api/", "/contact/thanks", "/contact/error"]) expect(body).toContain(`Disallow: ${path}`);
    expect(body).toContain(`Sitemap: ${CANONICAL_ORIGIN}/sitemap-index.xml`);
  });

  test("the sitemap lists exactly the indexable pages, each of which loads", async ({ request }) => {
    const index = await (await request.get("/sitemap-index.xml")).text();
    const sitemaps = [...index.matchAll(/<loc>([^<]+)<\/loc>/g)].map(match => new URL(match[1]).pathname);
    expect(sitemaps.length).toBeGreaterThan(0);

    const urls: string[] = [];
    for (const sitemap of sitemaps) {
      const response = await request.get(sitemap);
      expect(response.status(), sitemap).toBe(200);
      urls.push(...[...(await response.text()).matchAll(/<loc>([^<]+)<\/loc>/g)].map(match => match[1]));
    }
    const expected = PAGES.filter(page => page.indexable).map(page => canonicalFor(page.path));
    expect([...urls].sort()).toEqual([...expected].sort());
    for (const url of urls) {
      expect((await request.get(new URL(url).pathname, { maxRedirects: 0 })).status(), url).toBe(200);
    }
  });

  test("the RSS feed lists every post with links that load", async ({ request }) => {
    const response = await request.get("/rss.xml");
    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toMatch(/xml/);
    const feed = await response.text();
    expect(feed).toMatch(/^<\?xml version="1.0" encoding="UTF-8"\?><rss version="2.0">/);
    const links = [...feed.matchAll(/<item>[\s\S]*?<link>([^<]+)<\/link>/g)].map(match => match[1]);
    expect(links).toEqual(BLOG_POSTS.map(path => `${CANONICAL_ORIGIN}${path}`));
    for (const link of links) {
      expect((await request.get(new URL(link).pathname, { maxRedirects: 0 })).status(), link).toBe(200);
    }
  });

  test("the web manifest is valid and its icons exist at the declared sizes", async ({ request }) => {
    const response = await request.get("/site.webmanifest");
    expect(response.headers()["content-type"]).toMatch(/^application\/manifest\+json/);
    const manifest = (await response.json()) as { name: string; start_url: string; icons: Array<{ src: string; sizes: string; type: string }> };
    expect(manifest.name).toBe("Auto Router");
    expect(manifest.start_url).toBe("/");
    for (const icon of manifest.icons) {
      const file = await request.get(icon.src);
      expect(file.status(), icon.src).toBe(200);
      expect(file.headers()["content-type"], icon.src).toBe(icon.type);
      if (icon.type === "image/png") {
        // PNG IHDR: width and height are big-endian at bytes 16 and 20.
        const png = await file.body();
        expect(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`, icon.src).toBe(icon.sizes);
      }
    }
  });

  test("the share image is 1200x630 as declared", async ({ request }) => {
    const png = await (await request.get("/og-image.png")).body();
    expect([png.readUInt32BE(16), png.readUInt32BE(20)]).toEqual([1200, 630]);
  });
});

test.describe("Canonical URLs", () => {
  test("trailing-slash URLs redirect permanently to the canonical path", async ({ request }) => {
    for (const [from, to] of [
      ["/blog/", "/blog"],
      ["/features/", "/features"],
      ["/blog/deterministic-routing/?utm_source=rss", "/blog/deterministic-routing?utm_source=rss"]
    ]) {
      const response = await request.get(from, { maxRedirects: 0 });
      expect(response.status(), from).toBe(301);
      expect(response.headers().location, from).toBe(to);
    }
  });

  test(".html paths still load the page (no duplicate-content redirect loop)", async ({ request }) => {
    const response = await request.get("/features.html", { maxRedirects: 0 });
    expect(response.status()).toBe(200);
    expect(await response.text()).toContain(`<link rel="canonical" href="${CANONICAL_ORIGIN}/features">`);
  });

  test("unknown pages answer 404 with a noindex page", async ({ request }) => {
    const response = await request.get("/this-page-does-not-exist");
    expect(response.status()).toBe(404);
    const body = await response.text();
    expect(body).toContain('<meta name="robots" content="noindex, follow">');
    expect(body).toMatch(/<h1[^>]*>/);
  });
});
