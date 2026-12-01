# auto-router.in website

Marketing site for Auto Router, built as a static [Astro](https://astro.build) site. It is served by nginx on AWS EC2, and a small Node API sends contact-form enquiries through Amazon SES.

| Path | What it is |
|------|------------|
| `src/pages/` | Routes: home, features, savings report, case studies, blog, contact, security, privacy, accessibility, RSS |
| `src/content/` | Blog posts and case studies (Markdown content collections) |
| `src/data/` | Product, FAQ and testimonial data, plus the sanitised savings snapshot in `savings/` |
| `src/components/`, `src/layouts/`, `src/styles/` | UI building blocks, the SEO-aware base layout and the design tokens |
| `public/` | Icons, Open Graph image, `robots.txt`, web manifest and the vendored `dashboard.js` |
| `scripts/` | Savings-snapshot sync, image rendering and the `dist/` audit, with their tests |
| `api/` | Contact API (Node, SES v2) and its tests |
| `e2e/` | Playwright end-to-end suite that runs against the production Docker stack with a mocked SES ([README](e2e/README.md)) |
| `deploy/` | Docker Compose stack, nginx config, Terraform for EC2 and the [deployment runbook](deploy/README.md) |

## Develop

```bash
npm ci
npm run dev        # http://localhost:4321
```

| Script | Purpose |
|--------|---------|
| `npm test` | Unit tests for the scripts |
| `npm run check` | Astro and TypeScript diagnostics |
| `npm run build` | Static build into `dist/` |
| `npm run audit:dist` | Check `dist/` stays CSP-safe (no inline scripts or styles) with one `<h1>`, canonicals and a matching sitemap |
| `npm run preview` | Serve `dist/` locally |
| `npm run sync:report` | Refresh `src/data/savings/` from the local `auto-router --gains` dashboard (`~/.auto-router/dashboard/index.html`); output is sanitised, with no prompts or paths |
| `npm run assets:images` | Re-render the Open Graph image and icons with headless Edge or Chrome |

The contact API has its own `npm ci` and `npm test` in `api/`. The end-to-end suite lives in `e2e/`; see [e2e/README.md](e2e/README.md).

## Content rules

- Production serves a strict Content Security Policy (`script-src 'self'; style-src 'self'`). Do not use inline `<script>` code, `style=` attributes or `on*=` handlers; `npm run audit:dist` and CI fail if you do.
- Savings figures are estimates from the router's own accounting. Label them as such.
- Testimonials and the two sample case studies are placeholders and are marked as such on the page. Replace them only with quotes that have written approval.

## Deploy

See [deploy/README.md](deploy/README.md). CI runs from `.github/workflows/website.yml`: tests, type-check, build, dist audit, both Docker images, an nginx config test, the end-to-end suite, `terraform validate` and shellcheck.
