---
title: "Auto Router 0.3.5: staged bulk-writer preview and 1-step apply"
description: "Stage generated boilerplate and tests off-checkout, preview unified diffs, and publish safely with auto-router apply or the zero-dep Writer MCP."
pubDate: 2026-12-10
category: "Release"
readingMinutes: 3
---

Release 0.3.5 solves the copy-tax bottleneck in `bulk-writer`. Previously, delegated code came back through your parent model as JSON candidate text—forcing the parent to read and re-write the files itself. Now generated candidates stage off-checkout so you can review a unified diff and land changes in one step.

## Staged CLI workflow

Pass `--stage` on `bulk_write` or `auto-router execute`, or stage direct file content cleanly without touching your repository until approved:

```bash
auto-router stage --target tests/test_billing.py --from-file draft.py
auto-router preview <artifact_id>
auto-router apply <artifact_id> --approve
```

`auto-router status` and `auto-router reject <artifact_id>` let you inspect active revisions or discard drafts without creating stray files in your working tree.

## Safety and no-clobber guarantees

- **Off-checkout immutable store:** Staged operations, revisions, and application receipts live under `~/.cache/auto-router/staging` (or `AUTO_ROUTER_STAGING_DIR`), never inside your source tree.
- **No-clobber publication:** New-file applies use `O_CREAT | O_EXCL` by default. Updating existing files requires `--allow-existing` and verifies an unchanged `base_sha256` digest at both approval and write time.
- **Bound review challenges & rollback:** Previewing mints a session-bound challenge consumed by approval; new revisions invalidate prior receipts, symlinks and sensitive paths are rejected at apply time, and multi-file batches roll back cleanly if any file write fails.
- **Worker isolation:** Worker subprocesses run with `AUTO_ROUTER_NESTED=1` and cannot approve or apply staged artifacts.

## Zero-dependency Writer MCP server

Alongside `code-review-graph`, the packaged plugin now exposes a pure-stdlib JSON-RPC 2.0 stdio server (`scripts/run_writer_server.py`) wired into `.mcp.json`, `mcp.json`, and Antigravity's `mcp_config.json` with nine tools:

`router_capabilities`, `writer_prepare`, `writer_generate`, `artifact_stage`, `artifact_preview`, `artifact_approve`, `artifact_reject`, `artifact_apply`, and `writer_status`.

`auto-router report` (`--gains`) now tracks `staged`, `previewed`, `approved`, `applied`, and `rejected` counts so generated-vs-landed conversion stays measurable without claiming speculative savings.
