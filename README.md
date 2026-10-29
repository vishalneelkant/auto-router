# Auto Router

Auto Router is a context-aware plugin for GitHub Copilot CLI and Claude Code CLI. It makes deterministic routing decisions from task risk, operation, file size, estimated context use, references, and independent task count. It can delegate bounded work to the host's authenticated CLI backend or return structured actions for the parent agent.

**Release 0.3.0** adds opt-in bulk-writer recommendations for both hosts, validated
multi-file candidate batches, and writer lifecycle reporting with evidence-gated
savings. Automatic writer recommendations remain disabled by default; generated
files still require parent review, application, and verification.

## Requirements

- GitHub Copilot CLI 1.0.83 or later and/or Claude Code CLI
- Authenticate the CLI used by your host:

```text
copilot login
```

For Claude Code, run `claude auth login` and complete its authentication.

- Python 3.10 or later
- PyYAML for `workers/resolver.py`:

```powershell
python -m pip install pyyaml
```

No `AUTO_ROUTER_API_KEY` or `AUTO_ROUTER_API_URL` is required. Worker access is provided by the authenticated CLI selected for the request.

Claude Desktop's **local Code tab** supports the plugin's hooks and agents, but
CLI-backed workers still require the standalone `claude` command, Python, and
working CLI authentication in the Desktop environment. Desktop Chat can load
skills but does not run the routing hooks or agents. Cowork compatibility has not
been validated end-to-end. See the [official platform support matrix](https://claude.com/docs/plugins/platform-support.md).

- Optional: the bundled `code-review-graph` MCP server starts through `scripts/run_graph_server.py` (`.mcp.json` for Claude Code, `.copilot.mcp.json` for Copilot CLI). It reuses a `code-review-graph` already on your `PATH`; otherwise it runs the pinned `code-review-graph==2.3.9` via `uvx` (or `pipx run`). With neither [`uv`](https://docs.astral.sh/uv/) nor an existing install the plugin still works; knowledge-graph routes use their primary-model fallback. Run `code-review-graph build` once in a repository to build its graph.

## Install

The GitHub repository has **Internal** visibility, so any member of the Teradata GitHub enterprise can install it. Sign in with your Teradata GitHub account before installing.

### GitHub Copilot CLI

The installer clones this internal GitHub repository through Git, so every user needs GitHub CLI (`gh`), Copilot CLI, and their Teradata GitHub account. If your organization uses SSO, authorize the account as well. Run these commands in a normal PowerShell window as the same Windows user who runs Copilot; do not switch to an elevated Administrator window.

```powershell
gh auth login
gh auth setup-git
gh auth status
git ls-remote https://github.com/Vishal-Neelkanth_teradata/auto-router.git HEAD
copilot login
copilot plugin install Vishal-Neelkanth_teradata/auto-router
copilot plugin list
```

`git ls-remote` must succeed before installation; if it fails, resolve GitHub authentication or repository access first. `gh auth setup-git` configures Git to use the GitHub CLI login for the installer's non-interactive clone. The repository itself is the plugin, so do not add a `:subdirectory` suffix. Verify that `auto-router` appears in `copilot plugin list`, then start a new Copilot CLI session.

If installation reports `Cannot prompt because user interactivity has been disabled`, run `gh auth login` and `gh auth setup-git` as the same Windows user, then confirm `git ls-remote` succeeds. If it reports `Access is denied (os error 5)`, first check `copilot plugin list`; the plugin may already have installed despite the error. If it is listed, restart Copilot CLI rather than reinstalling. If it is not listed, close Copilot CLI and remove only the failed checkout before retrying:

```powershell
$checkout = Join-Path $env:LOCALAPPDATA 'copilot\marketplaces\Vishal-Neelkanth_teradata--auto-router'
if (Test-Path -LiteralPath $checkout) {
    Remove-Item -LiteralPath $checkout -Recurse -Force
}
copilot plugin install Vishal-Neelkanth_teradata/auto-router
```

If removing that checkout is also denied, contact your IT administrator to check permissions on that exact folder; do not run the installer as Administrator or delete the whole Copilot data directory.

When migrating from the former `copilot-router` plugin embedded in `vpt-viewpoint-e2e`, uninstall it first. In Windows Command Prompt, remove the old cached checkout if it remains:

```cmd
copilot plugin uninstall copilot-router
if exist "%USERPROFILE%\.copilot\installed-plugins\_direct\Vishal-Neelkanth_teradata--vpt-viewpoint-e2e--copilot-router" rmdir /s /q "%USERPROFILE%\.copilot\installed-plugins\_direct\Vishal-Neelkanth_teradata--vpt-viewpoint-e2e--copilot-router"
```

### VS Code Copilot (experimental, unverified)

VS Code's Copilot harness shares the Copilot CLI hook format and discovers plugins installed by the CLI. The read hook also accepts the `read_file` and `readFile` tool names, with `filePath`, `startLine` and `endLine` arguments. This has been tested with fixtures only, not in a live VS Code session. Worker summaries still run through the authenticated `copilot` CLI; without it the hook logs the failure and allows the original read, so nothing is blocked. The older VS Code Local harness uses different payloads and is not supported. Hooks are a Preview feature in VS Code.

### Claude Code: persistent user install

This repository is also a Claude Code marketplace (.claude-plugin/marketplace.json), so installation takes two commands:

```powershell
gh auth login
gh auth setup-git
claude plugin marketplace add https://github.com/Vishal-Neelkanth_teradata/auto-router.git
claude plugin install auto-router@auto-router-marketplace --scope user
claude plugin list
```

The plugin loads in the next Claude Code session, or run `/reload-plugins` in an open session.

### Claude Code: one session

To load the plugin for one session without installing it through a marketplace:

```powershell
$plugin = Join-Path $env:USERPROFILE 'plugins\auto-router'
gh repo clone Vishal-Neelkanth_teradata/auto-router $plugin
claude --plugin-dir $plugin
```

The Claude Code hook invokes `python3`; on Windows, make sure `python3 --version` works and that PyYAML is installed for that interpreter.

## Plugin Layout

```text
.
â”œâ”€â”€ plugin.json
â”œâ”€â”€ .claude-plugin/plugin.json
â”œâ”€â”€ skills/
â”‚   â”œâ”€â”€ bulk-reader/SKILL.md
â”‚   â””â”€â”€ bulk-writer/SKILL.md
â”œâ”€â”€ com.github.copilot/hooks/hooks.json
â”œâ”€â”€ hooks/hooks.json
â”œâ”€â”€ config/
â”‚   â”œâ”€â”€ capabilities.yaml
â”‚   â””â”€â”€ model_pricing.yaml
â”œâ”€â”€ router/
â”‚   â”œâ”€â”€ contracts.py
â”‚   â”œâ”€â”€ registry.py
â”‚   â”œâ”€â”€ context.py
â”‚   â”œâ”€â”€ policy.py
â”‚   â”œâ”€â”€ dispatcher.py
â”‚   â”œâ”€â”€ validation.py
â”‚   â”œâ”€â”€ cache.py
â”‚   â”œâ”€â”€ telemetry.py
â”‚   â”œâ”€â”€ classifier.py
â”‚   â””â”€â”€ cli.py
â”œâ”€â”€ scripts/
â”‚   â”œâ”€â”€ bulk_read.sh
â”‚   â”œâ”€â”€ bulk_write.sh
â”‚   â”œâ”€â”€ bulk_read.ps1
â”‚   â”œâ”€â”€ bulk_write.ps1
â”‚   â”œâ”€â”€ check_file_size.py
â”‚   â””â”€â”€ check_file_size_claude.py
â”œâ”€â”€ workers/
â”‚   â”œâ”€â”€ profiles.yaml
â”‚   â”œâ”€â”€ resolver.py
â”‚   â””â”€â”€ claude_backend.py
â””â”€â”€ tests/
```

For local development, load the checked-out plugin for one session with either host:

```powershell
copilot --plugin-dir .
claude --plugin-dir .
```

The native hooks cover Copilot's `view` tool and Claude Code's `Read` tool. Small files and targeted line ranges are left to the host. Full-file reads are evaluated by the shared policy engine; the default bulk-read gate is above 350 lines, at least 3 files, or approximately 7000 tokens, with a 1200-token minimum to avoid routing small contexts where worker overhead dominates.

## Routing Engine

Route a task without executing it:

```powershell
python .\router\cli.py route `
  --operation search `
  --risk low `
  --intent "Find callers and dependency impact" `
  --paths .\src\Service.java
```

Route and execute the selected action:

```powershell
python .\router\cli.py execute `
  --operation read `
  --risk low `
  --expected-output summary `
  --question "Explain the request flow" `
  --paths .\src\Service.java .\src\Handler.java .\src\Client.java
```

Both commands emit one versioned JSON object. Result kinds are:

- `worker`: validated output from `bulk-reader` or `bulk-writer`.
- `host_action`: a structured knowledge-graph or parallel-agent action for the parent session.
- `fallback`: the parent model must handle the task directly.

The parent retains debugging, architectural judgment, precise edits, high-risk or sensitive work, applying generated code, and final verification.

## Automatic preToolUse Handoff

When either host's pre-tool hook detects a qualifying full-file read, it automatically invokes the `bulk-reader` worker with a generic file-summary question. On success, the hook denies the original read and returns the validated summary and references in the permission-denial reason for the parent agent to use. The parent should not retry the full-file read; it can request targeted lines if the summary is insufficient. Copilot events use `toolName: "view"` and `toolArgs`; Claude Code events use `tool_name: "Read"` and `tool_input.file_path`. The router selects the matching worker backend.

If the worker CLI is unavailable, times out, returns an error, or produces an unusable result, the hook logs the failure and allows the original read instead of blocking it. Hook timeouts are set to 150 seconds to exceed the bulk-reader's 120-second worker timeout.

## Automatic Native Profile Guidance

Prompt hooks can recommend a native subagent profile for clear, low-risk
delegated work. The host remains the orchestrator: Auto Router does not start a
second CLI process, replace native delegation, or call a classifier model.

Guidance is enabled by default. Disable only Auto Router's prompt guidance with:

```powershell
$env:AUTO_ROUTER_AUTO_SELECTION_ENABLED = "false"
```

With guidance enabled, focused reads can select `quick-reader`, bounded
implementation can select `standard-worker`, and substantial non-debugging
analysis can select `deep-investigator`. Claude profiles set model and effort
(`haiku/low`, `sonnet/medium`, `opus/high`). Copilot profiles set model only
(`gpt-5-mini`, `gpt-6-luna`, `claude-sonnet-4.6`); they do not change the user's
`autoTier` or other global settings. Explicit model choices remain authoritative.

High-risk, security-sensitive, debugging, ambiguous, and unsupported prompts
receive no profile recommendation and stay with the host. Turning the flag off
does not disable the existing read/view worker hooks or any host-native
subagent. Claude profiles are in `agents/`; Copilot profiles are in
`com.github.copilot/agents/`.

Illustrative event:

```json
{
  "toolName": "view",
  "toolArgs": {
    "path": "src/example.py"
  }
}
```

Claude Code event:

```json
{
  "tool_name": "Read",
  "tool_input": {
    "file_path": "src/example.py"
  }
}
```

No manual forwarding is needed for hooked reads. To run a read directly through the router with a custom, task-specific question, pass the event on standard input:

PowerShell:

```powershell
python .\router\cli.py execute --request-file - --question "<the user's current task/question>"
```

Bash:

```bash
python3 ./router/cli.py execute --request-file - --question "<the user's current task/question>"
```

For direct CLI use, consume the validated result or fallback. Do not retry a full-file read that a hook successfully routed.

### Deterministic routes

| Route | Typical selection |
| --- | --- |
| `bulk-reader` | Read, summarize, search, or review 3+ files, a full file over 350 lines, or roughly 7,000+ tokens |
| `bulk-writer` | Low/medium-risk repetitive boilerplate generation grounded by reference files |
| `knowledge-graph` | Structural search, callers, dependencies, impact, architecture |
| `parallel-agents` | Two or more explicitly independent work items |
| `primary-model-fallback` | Ambiguous, debugging, precise-edit, sensitive, binary, high-risk, or unmatched work |

Thresholds, timeouts, result schemas, risk ceilings, and execution kinds are configured in `config/capabilities.yaml`.

The skill descriptions advertise these activation cases to the host. The automatic read hook is separate: it only intercepts qualifying full-file reads and does not invoke `bulk-writer`.

## Delegated Reads

Unix/macOS:

```bash
bash ./scripts/bulk_read.sh \
  --question "Explain the request flow" \
  --paths src/service.py src/client.py
```

Windows PowerShell:

```powershell
.\scripts\bulk_read.ps1 `
  --question "Explain the request flow" `
  --paths src/service.py src/client.py
```

The script creates a routed request. If eligible, the dispatcher selects the `bulk-reader` logical profile, checks the cache, invokes the selected worker CLI, validates the summary schema, and emits a `worker` result. Pass `--worker-backend claude_code_cli` to either wrapper to use Claude Code; the default remains `copilot_cli`.

The router keeps each worker prompt below the practical command-line limit (`AUTO_ROUTER_MAX_PROMPT_CHARS`, default 24000, clamped to 4000-30000). Large summary requests are split into line-aware chunks that each carry the question, file path, and line range; the chunk summaries are then merged by one worker reduce pass (with a deterministic merge if that pass fails). Generation requests that cannot be packaged safely return a typed fallback instead of silently truncating references.

### Windows PowerShell execution policy

The default Windows policy blocks unsigned `.ps1` scripts. Run the wrappers with a per-invocation bypass:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bulk_read.ps1 `
  --question "Explain the request flow" `
  --paths src/service.py src/client.py
```

Alternatives: `Set-ExecutionPolicy -Scope Process Bypass` (current shell only) or `Unblock-File .\scripts\*.ps1` for downloaded copies. The automatic hooks call `python` directly and are not affected.

Large summary chunks are executed with bounded concurrency (four worker
processes by default) to avoid serial Copilot CLI startup latency. Override
the limit for a controlled experiment with
`AUTO_ROUTER_WORKER_CONCURRENCY`; values above eight are capped.

## Knowledge Graph and Parallel Agents

These routes execute in the parent host, not in nested workers. A `host_action` result contains the query, paths, suggested graph operations, or independent task descriptions. The parent invokes the appropriate `code-review-graph` tools or agents and remains responsible for merging and verifying results.

The router subprocess cannot reliably inspect which MCP tool families are
installed in the parent session. Knowledge-graph actions therefore use
optimistic availability: use the suggested graph operations when
`code-review-graph` is present. Every graph action also includes a typed
`primary-model-fallback`. If the tool family is absent, unknown, or unavailable,
the parent must skip graph execution and use that fallback immediately rather
than waiting, retrying the router, or failing the task. The fallback preserves
the operation, risk, query, paths, and references and directs the primary agent
to use bounded code intelligence, searches, and targeted reads.

## Cache and Privacy

Validated worker results are cached by schema/capability version, normalized request metadata, repository identity, working marker, and file content hashes. Raw source and prompts are not persisted. Sensitive paths and binary inputs bypass delegation and caching.

The default cache location is:

```text
%USERPROFILE%\.auto-router\cache
```

Before switching from the old `copilot-router` name, migrate existing cache and report data with:

```powershell
python .\scripts\migrate_state.py
```

The migration copies the legacy cache, telemetry, and metrics files without overwriting existing files or deleting the old directory. New default writes use `%USERPROFILE%\.auto-router`. Existing `COPILOT_ROUTER_*` settings remain readable as deprecated fallbacks; matching `AUTO_ROUTER_*` settings take precedence.

Relevant settings include `AUTO_ROUTER_CACHE_DIR`, `AUTO_ROUTER_CACHE_DISABLED`, `AUTO_ROUTER_CACHE_BYPASS`, `AUTO_ROUTER_CACHE_TTL_SECONDS`, and `AUTO_ROUTER_CACHE_MAX_BYTES`.

### Prompt context

So that read summaries answer your actual task, the prompt hook stores your latest prompt locally in `%USERPROFILE%\.auto-router\state\prompt\`. Entries are keyed by a SHA-256 hash of the session or working directory, truncated to 2000 characters, scrubbed of secret-like tokens, and ignored after 10 minutes. The text is only used as the question for read workers. Disable it with `AUTO_ROUTER_PROMPT_CONTEXT_ENABLED=false`; tune with `AUTO_ROUTER_PROMPT_CONTEXT_TTL_SECONDS` and `AUTO_ROUTER_PROMPT_CONTEXT_MAX_CHARS`. Task-specific questions are part of the cache key, so they lower the cache hit rate.

### Parent model and savings

The savings report prices the direct baseline against your actual main model. Detection order: `AUTO_ROUTER_PARENT_MODEL`, a `model` field in the hook event, the Claude transcript, `~/.copilot/config.json`, then the prompt hook. When none identifies the model, the configured baseline is used and the report labels those records as assumed.

## Telemetry

Routing telemetry is redacted and excludes source, prompts, worker responses, credentials, and secrets. It records route decisions, duration, cache state, retry/validation/fallback outcomes, and token estimates in:

```text
%USERPROFILE%\.auto-router\telemetry.jsonl
```

`router_gain.py` reports route counts, success and fallback rates, cache hits, validation failures, retries, latency, and token estimates. Existing `metrics.jsonl` events remain supported.

## Classifier Extension

`router/classifier.py` defines a disabled classifier boundary for a later release. Deterministic policy remains authoritative. A future classifier may only suggest a route for eligible low-confidence requests and must meet a configured confidence threshold; failure returns to the parent model.

## Delegated Writes

Bulk-writer is for predictable, reference-based boilerplate only. It returns a schema-validated candidate inside a JSON result; it does not overwrite source files.

Automatic writer recommendations are a separate, default-off trial feature:

```powershell
$env:AUTO_ROUTER_WRITER_SELECTION_ENABLED = "true"
```

Set this before starting Copilot or Claude. Clear it or set it to `false` to
disable writer recommendations. Explicit skill invocation does not require the
flag. Both hosts recommend the **bulk-writer skill**, not a native worker agent,
for clearly eligible generation. Existing native quick/standard/deep
recommendations are unchanged. Prompt hints are advisory; execution still checks
references, risk, and budgets. Debugging, architectural redesign, security work,
migrations, deployment, precise edits, and test execution stay with the parent.

Run the installed script by its absolute plugin path while keeping the target
repository as the working directory:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "<plugin-root>\scripts\bulk_write.ps1" `
  --cwd "<target-repository>" `
  --question "Generate repetitive tests matching the reference style. Specify the behaviors for FirstTest and SecondTest." `
  --paths tests\ExistingTest.java `
  --targets tests\FirstTest.java tests\SecondTest.java
```

For Claude append `--worker-backend claude_code_cli`; Copilot is the default.
Bash uses `<plugin-root>/scripts/bulk_write.sh` with the same arguments.
Reference paths must exist; target paths are repository-relative and may be new.
Forward the recommendation's `--request-id` to correlate its lifecycle.
`--parent-model` records a known parent model for accounting, not a worker override.

With targets, `payload.worker_output` is
`{"schema_version":1,"kind":"candidate_batch","artifacts":[{"target":"...","content":"...","language":"..."}]}`.
The entire batch is rejected if it is incomplete, malformed, duplicated, escaping,
excluded, or oversized. Resolved destinations are checked too. Default limits
are three reference files / 200 input lines / approximately 4,000 input tokens,
and independently three output artifacts / 16,000 response characters
(`config/capabilities.yaml`). Generation prompts are never split into independent
reader-style chunks. Without targets, the existing single `candidate_code`
contract remains supported, including the reference-style test example.

Review generated output, apply it through the primary agent, and run the narrowest relevant test or compiler check. Do not use bulk-writer for debugging, security-sensitive code, migrations, deployments, or architectural decisions.

Router-gain now shows writer usage even when there are no executions and
distinguishes recommendations, attempts, fallbacks, validated generation, and
cache reuse. Default reports incorporate writer lifecycle telemetry; a custom
metrics file needs an explicit `--telemetry-file` to merge that evidence.
Writer credit/net savings are **N/A** without a matched direct-generation
baseline and parent review/application cost evidence. CLI token estimates and
configured pricing are not exact billing.

Keep automatic recommendations default-off until controlled trials pass for
**both** hosts, including generated-code checks and verified positive end-to-end
savings. A successful Copilot trial alone does not establish that gate. An
expired Claude OAuth session must be renewed through the host's normal login
flow; the router surfaces it as fallback rather than bypassing authentication.

For an unpublished local checkout, start a development host with
`copilot --plugin-dir "<checkout>"` or `claude --plugin-dir "<checkout>"`.
Installed copies do not automatically follow working-tree edits. After a
reviewed release is available, use the supported plugin update command for the
installed source (`copilot plugin update auto-router` or
`claude plugin update auto-router@auto-router-marketplace`) and restart the host.
Do not patch installed cache files as the source of truth.

## Model Profiles

Profiles are logical capabilities, not provider credentials:

```yaml
profiles:
  bulk-reader:
    models:
      - id: fast
        model: <Copilot-supported-model>
        priority: 1
      - id: claude-code
        backend: claude_code_cli
        model: sonnet
        priority: 1
```

Entries without a `backend` use `copilot_cli` for backward compatibility. Claude Code entries use `backend: claude_code_cli`; host hook events choose their matching backend automatically. Direct CLI requests and the bulk wrappers accept `--worker-backend copilot_cli` or `--worker-backend claude_code_cli`. For a session-wide default, set `AUTO_ROUTER_WORKER_BACKEND`; direct requests default to Copilot when it is unset. Each model identifier must be accepted by its selected CLI and available to that CLI's authenticated account. You can override the model for a profile:

```powershell
$env:AUTO_ROUTER_BULK_READER_MODEL = "<model-supported-by-selected-backend>"
```

## Tests

Run the offline tests from the repository root:

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```

The tests mock worker subprocess execution for both backends. They do not consume CLI quota or send source files to an external API.

The offline evaluation also checks profile selection and host mappings,
high-risk/debug/ambiguous fallback, explicit model overrides, opt-out behavior,
and estimated net credit/token savings with prompt-hint token overhead.

## Token Usage Estimates

Each successful delegation records an estimated event in:

```text
%USERPROFILE%\.auto-router\metrics.jsonl
```

Override the location for a session or test:

```powershell
$env:AUTO_ROUTER_METRICS_FILE = "$PWD\router-metrics.jsonl"
```

View an `rtk gain`-style summary:

```powershell
python .\scripts\router_gain.py
```

Filter the report or emit machine-readable output:

```powershell
python .\scripts\router_gain.py --profile bulk-reader --since 7d
python .\scripts\router_gain.py `
  --parent-model claude-opus-4.8
python .\scripts\router_gain.py --json
```

The default human report is intentionally small: it shows token processing and
credit savings for `bulk-reader`, `bulk-writer`, and the total. Pass the model
the user would have used directly with `--parent-model` (or set
`AUTO_ROUTER_PARENT_MODEL`) so the comparison is meaningful. Rates are loaded from
`config/model_pricing.yaml` and are expressed as credits per million tokens.
The worker model comes from each metrics event. The direct baseline uses the
parent model recorded in `parent_model`, `primary_model`, or
`primary_model_name`; events without pricing for both models are counted as
unpriced instead of using a silent default. The human report identifies
unpriced model names and excludes those records from credit savings. JSON keeps
the structured `records_missing_model_pricing` and `unpriced_models` fields
without adding a prose warning.

Net token savings compare source tokens against worker input/output plus the
returned summary and include cache-hit records. The cache row's estimated worker
tokens avoided is shown separately; adding that estimate again to net savings
would double-count cache hits.

The credit formulas are:

```text
Direct credits =
  original source input at the parent model's input rate
  + returned output at the parent model's output rate

Routed credits =
  worker input/output at the worker model's rates
  + returned output at the parent model's output rate
```

Input tokens can be split into regular input, cache-read, and cache-write
tokens when those fields are present in telemetry. Use a different pricing
file with:

```powershell
python .\scripts\router_gain.py `
  --pricing-file .\path\to\model_pricing.yaml `
  --json
```

Token counts remain available as diagnostics. The report separates primary
context reduction from whole-system usage:

```text
Primary context avoided = source tokens - returned summary tokens
Worker processing       = worker input tokens + worker output tokens
End-to-end routed usage = worker processing + returned summary tokens
Net tokens saved        = source tokens - end-to-end routed usage
```

It also shows profile/model breakdowns, cache-hit estimates, operational rates,
and data-quality counts. Cache savings are reported only when cached records
have explicitly marked non-cached records for the same profile; the estimate
uses that profile's observed average worker processing cost.

These values use the rough estimate of four characters per token. They are not exact billing or quota measurements. A positive primary reduction can coexist with a positive total token change because the worker is an additional CLI session.
Failed attempts that terminate through a subprocess timeout may have consumed
tokens that the local process cannot observe, so reported net savings can be
optimistic when timeouts occur.
Credit results are also estimates: they depend on the configured rates and the
telemetry fields available for each event. They do not guarantee the exact
credits charged by either provider.

## Limitations

- Nested workers are additional Copilot CLI or Claude Code CLI processes and may consume additional quota.
- Context usage is estimated when the parent does not supply an explicit percentage.
- Bulk-writer does not write candidate files automatically.
- Bash scripts require Bash or WSL on Windows; use the PowerShell wrappers on Windows.
- Host-action results require the parent agent to invoke graph tools or subagents.
- A live worker smoke test requires an existing login for the selected CLI and available model identifiers.

To disable the plugin, remove `--plugin-dir .` from the host invocation or disable it through the host's plugin management.
