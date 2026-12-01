import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL ?? "https://localhost:8443";
const isCI = Boolean(process.env.CI);

// Specs in tests/browser run in every browser and device. Specs in tests/http and
// tests/layout are browser-independent or set their own viewport, so they run once.
// tests/rate-limit floods the nginx contact limit and therefore runs last.
const browserProjects = [
  { name: "desktop-chromium", use: { ...devices["Desktop Chrome"] } },
  { name: "desktop-firefox", use: { ...devices["Desktop Firefox"] } },
  { name: "desktop-webkit", use: { ...devices["Desktop Safari"] } },
  { name: "mobile-chrome", use: { ...devices["Pixel 7"] } },
  { name: "mobile-safari", use: { ...devices["iPhone 14"] } }
].map(project => ({ ...project, testDir: "./tests/browser" }));

export default defineConfig({
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: true,
  forbidOnly: isCI,
  retries: isCI ? 1 : 0,
  workers: isCI ? 2 : 4,
  globalSetup: "./tests/global-setup.ts",
  reporter: [
    ["list"],
    ["html", { open: "never", outputFolder: "playwright-report" }],
    ["json", { outputFile: "test-results/results.json" }]
  ],
  use: {
    baseURL,
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure"
  },
  projects: [
    ...browserProjects,
    { name: "http", testDir: "./tests/http" },
    { name: "layout", testDir: "./tests/layout", use: { ...devices["Desktop Chrome"] } },
    {
      name: "rate-limit",
      testDir: "./tests/rate-limit",
      use: { ...devices["Desktop Chrome"] },
      dependencies: [...browserProjects.map(project => project.name), "http", "layout"]
    }
  ]
});
