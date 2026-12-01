---
title: "Auto Router 0.3.3: a browser-only savings dashboard"
description: "auto-router --gains now opens a static dashboard preloaded with your local metrics, telemetry and model pricing — no server, no packages, nothing uploaded."
pubDate: 2026-11-04
category: "Release"
readingMinutes: 3
---

Release 0.3.3 turns the savings report into a **browser-only dashboard**. Run one command and it opens preloaded with your own history:

```bash
auto-router --gains
```

## What it reads

- `metrics.jsonl` — one estimated event per successful delegation (or the file set in `AUTO_ROUTER_METRICS_FILE`).
- `telemetry.jsonl` — optional, redacted routing telemetry.
- `config/model_pricing.yaml` — the bundled model pricing used to price direct and routed token estimates.

Copilot credits convert at **$0.01 USD per credit**.

## What it shows

Total estimated savings, savings rate, event count, cache hits, a direct-versus-routed cost comparison and a monthly savings trend. When no history exists it shows an empty state rather than inventing values.

## Private by default

The dashboard is static HTML, CSS and JavaScript. It writes a snapshot under `~/.auto-router/dashboard/` that stays on your device and is not uploaded. If you open the page without a snapshot, file pickers let you load metrics, telemetry and pricing files — the browser reads them locally.

## See it with real data

We published a sanitised snapshot of our own usage on the [savings report](/savings-report) page. It uses the exact same dashboard code, so you can compare it with your own numbers.
