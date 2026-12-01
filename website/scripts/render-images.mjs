#!/usr/bin/env node
/**
 * Renders the social card and PNG app icons with a locally installed Chromium browser
 * (Edge or Chrome) in headless mode. Outputs are committed, so this only runs when the
 * artwork changes: `npm run assets:images`. Set BROWSER to override the browser path.
 */
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(fileURLToPath(new URL("..", import.meta.url)));
const publicDir = join(root, "public");

const CANDIDATES = [
  process.env.BROWSER,
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser"
].filter(Boolean);

const browser = CANDIDATES.find(candidate => existsSync(candidate));
if (!browser) {
  console.error("No Chromium-based browser found. Set BROWSER to its executable path.");
  process.exit(1);
}

const JOBS = [
  { source: join(root, "scripts", "og-image.html"), output: "og-image.png", width: 1200, height: 630 },
  { source: join(publicDir, "favicon.svg"), output: "icon-512.png", width: 512, height: 512, transparent: true },
  { source: join(publicDir, "favicon.svg"), output: "icon-192.png", width: 512, height: 512, scale: 192 / 512, transparent: true },
  { source: join(publicDir, "favicon.svg"), output: "apple-touch-icon.png", width: 512, height: 512, scale: 180 / 512 }
];

const profile = mkdtempSync(join(tmpdir(), "auto-router-render-"));
try {
  for (const job of JOBS) {
    const args = [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
      `--user-data-dir=${profile}`,
      // Headless Chromium enforces a minimum window width, so small icons are rendered
      // at the source size and scaled down with the device pixel ratio.
      `--force-device-scale-factor=${job.scale ?? 1}`,
      `--window-size=${job.width},${job.height}`,
      `--screenshot=${join(publicDir, job.output)}`,
      "--virtual-time-budget=3000"
    ];
    if (job.transparent) args.push("--default-background-color=00000000");
    else args.push("--default-background-color=121212ff");
    args.push(pathToFileURL(job.source).href);
    execFileSync(browser, args, { stdio: "ignore", timeout: 60_000 });
    const size = (value) => Math.round(value * (job.scale ?? 1));
    console.log(`Rendered public/${job.output} (${size(job.width)}x${size(job.height)})`);
  }
} finally {
  rmSync(profile, { recursive: true, force: true });
}
