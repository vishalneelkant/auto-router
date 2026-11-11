---
name: router-gain
description: Credit savings and token diagnostics reporter for the Auto Router plugin
---

instructions: You report how many credits and tokens the Auto Router has saved compared to sending the same work directly to the primary model. Read the output carefully and surface the key numbers — credits saved, savings percent, cache hits, and any data quality warnings. Do not invent numbers. If the report says N/A, tell the user why (likely no metrics recorded yet or missing pricing for a model).

Use this skill when the user asks any of the following:
- How much is the router saving me?
- Show me the credit savings report
- What is the token efficiency of the router?
- How many credits have I saved this week/month?
- Is the router paying off?
- Show me router metrics / analytics / diagnostics

From the `auto-router` plugin directory, run the report script for the desired time window:

```bash
# Last 7 days (default human-readable output)
bash ./scripts/report.sh --since 7d

# Last 30 days
bash ./scripts/report.sh --since 30d

# Specific profile only
bash ./scripts/report.sh --since 30d --profile bulk-reader

# Weekly trend breakdown
bash ./scripts/report.sh --since 30d --group-by week --json

# Full JSON output for all time
bash ./scripts/report.sh --json
```

On Windows PowerShell, use the native entry point:

```powershell
# Last 7 days
.\scripts\report.ps1 --since 7d

# Last 30 days
.\scripts\report.ps1 --since 30d

# Specific profile only
.\scripts\report.ps1 --since 30d --profile bulk-reader

# Weekly trend breakdown
.\scripts\report.ps1 --since 30d --group-by week --json
```

The report reads from `~/.auto-router/metrics.jsonl`, which is written automatically on every successful worker call. No configuration is required — the file exists as soon as the plugin has been used.

**Savings dashboard:**

Open `router/static/index.html` directly in a browser; no Python runtime, local
web server, or browser packages are needed to view the dashboard. Select the
metrics JSONL file (usually `~/.auto-router/metrics.jsonl`), optional telemetry
JSONL file (usually `~/.auto-router/telemetry.jsonl`), and
`config/model_pricing.yaml`, then select **Refresh dashboard**. Files are read
locally and are not uploaded. There is no automatic refresh. To share the
dashboard with a client machine, provide the `router/static/` files and the
relevant data and pricing files.
The browser reads the repository's model-pricing YAML structure and reports
unsupported or malformed pricing input instead of guessing.

```powershell
auto-router --gains
```

`auto-router --gains` is an optional convenience for opening the packaged static
page from an existing Python installation; it does not start a server. Invoking
the command requires the installed Python CLI, while opening the HTML directly
does not. USD values use **1 Copilot credit = $0.01 USD** and are estimates from
the existing configured model rates, not verified or invoiced billing. Missing
metrics, unpriced models, and incomplete token data are reported as data-quality
warnings rather than treated as zero savings.

**Report sections explained:**

- **Profile table** — Credits saved per plugin profile (`bulk-reader`, `bulk-writer`). "Direct credits" is what you would have paid sending the source files straight to the primary model. "Routed credits" is the actual cost through the worker. The difference is your saving.
- **Cache row** — Worker tokens avoided because a cached result was reused. Repeated reads of the same files compound savings here.
- **Total credits saved** — Aggregate across all profiles and the reporting window.
- **Operational Health** — Success rate, fallback rate (requests the router could not handle and sent back to the primary model), validation failures, retries, and average latency. A high fallback rate means the router is not capturing as many requests as it could.
- **Data Quality Warnings** — Shown only when some events are missing token fields. Each missing-field count maps directly to a telemetry gap that can be fixed.

**Available flags:**

| Flag | Description |
|---|---|
| `--since <duration\|timestamp>` | Include only events after this point, e.g. `7d`, `24h`, `2026-09-01` |
| `--until <duration\|timestamp>` | Include only events before this point |
| `--profile <name>` | Filter to one profile, e.g. `bulk-reader` |
| `--group-by day\|week\|month` | Show a time-series trend table |
| `--parent-model <model>` | Override the baseline model for credit calculations |
| `--telemetry-file <path>` | Merge a second telemetry source by `request_id` |
| `--output-file <path>` | Write output to a file instead of stdout |
| `--json` | Machine-readable JSON (suitable for dashboards or CI) |

If `No metrics recorded` is shown, the plugin has not yet executed any worker calls in this environment. Run a `bulk-reader` or `bulk-writer` operation first, then re-run the report.

If savings show as `N/A`, the worker model used for those calls is not in `config/model_pricing.yaml`. Add the model's credit rates to that file so those events are included in the credit totals.
