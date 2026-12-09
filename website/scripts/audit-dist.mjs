// Audits the built site in dist/ for the rules the production CSP and SEO setup depend on:
//   - no inline executable scripts, inline styles, <style> blocks or on* handler attributes
//     (the CSP allows only same-origin scripts and styles);
//   - exactly one <h1>, a <title> and a meta description on every page;
//   - a canonical URL on every indexable page;
//   - the sitemap lists exactly the indexable pages.
// Usage: node scripts/audit-dist.mjs [distDir]
import { readFileSync, readdirSync, existsSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const SITE = "https://auto-router.duckdns.org";
const DATA_SCRIPT_TYPES = new Set(["application/json", "application/ld+json"]);

function htmlFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return htmlFiles(path);
    return entry.name.endsWith(".html") ? [path] : [];
  });
}

function urlFor(distDir, file) {
  const path = relative(distDir, file).split(sep).join("/").replace(/\.html$/, "");
  if (path === "index") return `${SITE}/`;
  return `${SITE}/${path.replace(/\/index$/, "")}`;
}

function attribute(tag, name) {
  const match = tag.match(new RegExp(`\\s${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, "i"));
  return match ? (match[1] ?? match[2] ?? match[3]) : undefined;
}

export function auditPage(html) {
  const problems = [];
  const openingTags = html.match(/<[a-zA-Z][^>]*>/g) ?? [];

  for (const tag of openingTags.filter((t) => /^<script\b/i.test(t))) {
    const type = attribute(tag, "type")?.toLowerCase();
    if (attribute(tag, "src") === undefined && !DATA_SCRIPT_TYPES.has(type)) {
      problems.push(`inline script: ${tag.slice(0, 80)}`);
    }
  }
  if (/<style\b/i.test(html)) problems.push("<style> block");
  for (const tag of openingTags) {
    if (/\sstyle\s*=/i.test(tag)) problems.push(`style attribute: ${tag.slice(0, 80)}`);
    if (/\son[a-z]+\s*=/i.test(tag)) problems.push(`event handler attribute: ${tag.slice(0, 80)}`);
  }

  const h1Count = (html.match(/<h1\b/gi) ?? []).length;
  if (h1Count !== 1) problems.push(`expected one <h1>, found ${h1Count}`);
  if (!/<title>[^<]+<\/title>/i.test(html)) problems.push("missing <title>");
  if (!/<meta\s[^>]*name="description"[^>]*content="[^"]+"/i.test(html)) problems.push("missing meta description");

  const robots = html.match(/<meta\s[^>]*name="robots"[^>]*>/i)?.[0];
  const indexable = !(robots && /noindex/i.test(attribute(robots, "content") ?? ""));
  const canonicalTag = (html.match(/<link\s[^>]*rel="canonical"[^>]*>/i) ?? [])[0];
  const canonical = canonicalTag ? attribute(canonicalTag, "href") : undefined;
  if (indexable && !canonical) problems.push("indexable page without a canonical URL");

  return { problems, indexable, canonical };
}

export function sitemapUrls(distDir) {
  return readdirSync(distDir)
    .filter((name) => /^sitemap-\d+\.xml$/.test(name))
    .flatMap((name) => [...readFileSync(join(distDir, name), "utf8").matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]));
}

export function auditDist(distDir) {
  const problems = [];
  const indexable = new Set();

  for (const file of htmlFiles(distDir)) {
    const url = urlFor(distDir, file);
    const page = auditPage(readFileSync(file, "utf8"));
    problems.push(...page.problems.map((p) => `${relative(distDir, file)}: ${p}`));
    if (!page.indexable) continue;
    indexable.add(url);
    if (page.canonical && page.canonical !== url) {
      problems.push(`${relative(distDir, file)}: canonical ${page.canonical} does not match ${url}`);
    }
  }

  if (!existsSync(join(distDir, "sitemap-index.xml"))) problems.push("sitemap-index.xml is missing");
  const listed = new Set(sitemapUrls(distDir));
  for (const url of listed) if (!indexable.has(url)) problems.push(`sitemap lists a non-indexable or missing page: ${url}`);
  for (const url of indexable) if (!listed.has(url)) problems.push(`indexable page missing from sitemap: ${url}`);

  return { problems, pages: indexable.size, sitemap: listed.size };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const distDir = process.argv[2] ?? fileURLToPath(new URL("../dist", import.meta.url));
  const { problems, pages, sitemap } = auditDist(distDir);
  if (problems.length) {
    console.error(`dist audit failed with ${problems.length} problem(s):\n- ${problems.join("\n- ")}`);
    process.exit(1);
  }
  console.log(`dist audit passed: ${pages} indexable pages, ${sitemap} sitemap URLs, no inline scripts or styles.`);
}
