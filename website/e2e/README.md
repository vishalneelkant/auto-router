# End-to-end tests

Playwright tests that run against the real production stack (`deploy/docker-compose.yml`: nginx with the built site, and the contact API) on your machine. Only Amazon SES is replaced, by a small mock in `mock-ses/` that stores messages so tests can read them.

## Run

Needs Docker and Node 24.

```bash
cd website/e2e
npm ci
npx playwright install --with-deps   # first time only
npm run stack:up                     # builds and starts nginx, the API and the SES mock
npm test
npm run report                       # open the HTML report
npm run stack:down
```

The site is served at `https://localhost:8443` with a self-signed certificate. Ports and the allowed origin are in `.env.e2e`; `docker-compose.e2e.yml` lists every difference from production.

After changing the site, nginx config or API, rebuild with `npm run stack:up` again before testing.

## Projects

| Project | Folder | What it covers |
|---------|--------|----------------|
| `desktop-chromium`, `desktop-firefox`, `desktop-webkit`, `mobile-chrome`, `mobile-safari` | `tests/browser` | Navigation and menus, every page's content, the contact form with and without JavaScript, axe WCAG 2.2 AA scans in the light and dark themes, console and CSP errors |
| `http` | `tests/http` | TLS and security headers, redirects, caching, the contact API contract (validation, origin checks, injection, log privacy), SEO metadata, sitemap, RSS and structured data |
| `layout` | `tests/layout` | No horizontal scrolling from 320 to 1440 px, a reachable menu at every width, 200% text zoom |
| `rate-limit` | `tests/rate-limit` | nginx's contact rate limit and an API outage. Runs last and alone because it stops the API container and exhausts the limit |

Run one project with `npx playwright test --project=http`. Add `--no-deps` to run `rate-limit` on its own.

## Notes

- nginx allows 10 contact requests a minute per address. Tests that post through nginx call `withContactSlot` in `tests/helpers.ts`, which spaces them out across workers. After a `rate-limit` run, wait about a minute before running the contact tests again.
- `rate-limit` stops and restarts the API container (`E2E_API_CONTAINER`, default `auto-router-e2e-api-1`).
- CI runs this suite in the `e2e` job of `.github/workflows/website.yml` and uploads `playwright-report/` and `test-results/`.
