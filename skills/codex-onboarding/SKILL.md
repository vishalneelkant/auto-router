---
name: codex-onboarding
description: Explain Auto Router's Codex integration, local requirements, and safe usage boundaries.
---

# Auto Router on Codex

Auto Router provides Codex with reusable skills, an optional local code-review-graph MCP server, and conservative prompt-time task guidance. Prompt guidance is advisory: it does not switch Codex models, create an agent profile, or authorize external work.

## Local requirements

- Codex must run on the local desktop because the bundled graph server uses stdio and local executables.
- Python 3.10 or later is required for the routing hook and Python CLI routes; PyYAML is required for CLI routes.
- The graph server is optional. It uses an installed `code-review-graph` executable or `uvx`/`pipx`, schedules non-blocking incremental updates when commits advance (opt out via `AUTO_ROUTER_AUTO_GRAPH_SYNC=false`), and can be verified anytime with `auto-router doctor --fix`.
- Review and trust the plugin's hook in Codex before it runs. Hook trust is separate from enabling the plugin.

## Use

- For focused lookups, prefer targeted file reads and concise line references.
- For broad read-only work, invoke `bulk-reader` and use a Codex-native subagent when useful. The skill does not launch a worker CLI.
- For relationship tracing or architecture questions, use the graph MCP tools when the repository graph is available and current; otherwise continue with ordinary repository analysis.
- `bulk-writer` invokes the configured Copilot or Claude CLI worker. Use it from Codex only when the user explicitly requests that external backend and it is installed and authenticated. It returns candidate code for review; it does not apply changes.
- Keep the selected Codex model and user instructions authoritative. Auto Router does not block or rewrite Codex file reads.

