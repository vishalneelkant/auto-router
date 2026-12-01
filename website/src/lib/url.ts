/**
 * Build the canonical URL for a page. With `build.format: "file"` Astro may
 * report paths such as `/features.html` or `/index.html`; canonical URLs are
 * extension-less and never end in a trailing slash (except the root).
 */
export function canonicalUrl(pathname: string, site: URL | undefined): string {
  if (!site) throw new Error("`site` must be set in astro.config.mjs");
  let path = pathname.replace(/\.html$/, "").replace(/\/index$/, "/");
  if (path.length > 1) path = path.replace(/\/+$/, "");
  return new URL(path || "/", site).href;
}

/** True when `href` is the current page or a parent section of it. */
export function isCurrent(href: string, pathname: string): boolean {
  if (href.includes("#")) return false;
  const clean = pathname.replace(/\.html$/, "").replace(/\/index$/, "").replace(/\/+$/, "") || "/";
  return clean === href || (href !== "/" && clean.startsWith(`${href}/`));
}

export function formatDate(date: Date): string {
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}
