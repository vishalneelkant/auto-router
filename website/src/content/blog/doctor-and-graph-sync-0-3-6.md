---
title: "Auto Router 0.3.6: zero-friction doctor and Auto Graph Sync"
description: "Audit host auth, hook wiring, graph tools, and pricing with auto-router doctor, plus automatic incremental code-review-graph sync on git changes."
pubDate: 2026-12-10
category: "Release"
readingMinutes: 3
---

Release 0.3.6 eliminates silent routing misconfigurations—deleted Python paths inside hooks, expired CLI logins, unpriced model metrics, and stale repository graphs that quietly fall back to the primary model.

## One-command diagnostics and repair

Run `auto-router doctor` in any workspace to verify your entire setup:

```bash
auto-router doctor --repo .
auto-router doctor --fix --repo .
```

- **Host & hook wiring:** Validates Antigravity, GitHub Copilot CLI, Claude Code CLI (`claude auth status`), and Codex configs and Python interpreter paths, upgrading stale Antigravity bundles automatically with `--fix`.
- **Graph tooling currency:** Checks `code-review-graph`, `uvx`, and `pipx` readiness, preferring pinned `uvx code-review-graph==2.3.9` over older global binaries (`< 2.3.9`).
- **Pricing & telemetry audit:** Verifies every model in `workers/profiles` and highlights any unpriced model names appearing in local `metrics.jsonl` or `telemetry.jsonl`.

## Automatic incremental graph sync

- Prompt hooks and MCP startup (`scripts/run_graph_server.py`) check graph freshness via fast `.git/HEAD` reads and schedule lock-guarded background `code-review-graph update` refreshes within a configurable cooldown (`AUTO_ROUTER_AUTO_GRAPH_SYNC=false` opts out).
- If an existing `.code-review-graph/graph.db` came from a different repository root, `auto-router doctor --fix` / `auto-router graph sync` automatically rebuilds it cleanly.
- Optional `auto-router graph install-hooks` chains non-blocking sync onto `.git/hooks/post-commit` and `post-merge` without overwriting existing hooks.
