# Auto Router

Auto Router is a context-aware plugin for Codex, GitHub Copilot CLI, and Claude Code CLI.
It makes deterministic routing decisions from task risk, operation, file size,
estimated context use, references, and independent task count. Bulk-reader
guidance delegates through the host's native agent mechanism; bulk-writer can
invoke authenticated Copilot or Claude CLI workers. The parent retains judgment,
review, application, and verification.

## Release highlights

**Release 0.3.6** introduces `auto-router doctor [--fix]` (auditing host CLI
auth, hook/MCP interpreter wiring, `uvx`/`code-review-graph` readiness, repo
graph freshness, and pricing currency) alongside non-blocking Auto Graph Sync
across prompt hooks, MCP startup, and optional chained git hooks
(`auto-router graph install-hooks`).

**Release 0.3.5** adds the staged `bulk-writer` apply flow (`auto-router stage`,
`auto-router preview`, `auto-router apply --approve`, `--stage` on
`execute`/`bulk_write`) and a zero-dependency local `auto-router-writer` stdio
MCP server (`scripts/run_writer_server.py`). Generated candidates are staged
outside the repository with unified diff previews, session-bound review
challenges, no-clobber (`O_CREAT | O_EXCL`) atomic publication, and lifecycle
metrics in `auto-router report`.

**Release 0.3.3** provides a browser-only savings dashboard. `auto-router --gains`
opens it preloaded from local metrics and telemetry history with the configured
model pricing, without a local server or frontend packages. Copilot credits convert
at **$0.01 USD per credit**.

**Release 0.3.2** adds an interactive savings dashboard for reviewing historical
estimated routing savings from the standalone `auto-router` command.

**Release 0.3.1** adds portable graph MCP packaging for current Copilot clients,
path-safe Copilot hooks, explicit graph-launch failure diagnostics, and
Windows/Linux regression coverage. GUI plugin/MCP discovery is user-confirmed;
actual GUI tool and hook execution remain unverified. Claude's separate MCP
configuration and the uvx/pipx graph-launch fallback are preserved.

**Release 0.3.0** adds opt-in bulk-writer recommendations for both hosts, validated
multi-file candidate batches, and writer lifecycle reporting with evidence-gated
savings. Automatic writer recommendations remain disabled by default; generated
files still require parent review, application, and verification.

| Feature | Current behavior |
| --- | --- |
| Native agent guidance | Conservative quick/standard/deep recommendations; enabled by default |
| Automatic full-file read guidance | Claude/Copilot read hooks recommend a host-native quick-reader only when estimated parent-context savings are positive; Codex receives prompt-time guidance and does not intercept reads |
| Bulk-writer | Reference-grounded generation of candidates only; recommendations require explicit opt-in |
| Candidate batches | Exact target matching, path validation, and independent input/output budgets |
| Graph and parallel routes | Structured actions for the parent, not automatic nested execution |
| Gain reporting | Separates reader compression from writer generation; no established equal-quality end-to-end writer savings |

## Host support

| Host surface | Status and requirements |
| --- | --- |
| Codex desktop and CLI | Local plugin package with prompt-time advisory guidance, skills, and optional local graph MCP. Requires Python 3.10+ for hooks and PyYAML for CLI routes, plus hook trust review. Codex model selection is not changed; full-file read interception and Codex-native worker execution are not provided. |
| GitHub Copilot CLI | Released target; requires authenticated `copilot`, Python, and PyYAML |
| Claude Code CLI | Released target; requires authenticated `claude`, Python, and PyYAML |
| Claude Desktop, local Code | Platform can load plugin hooks/agents/MCP; standalone worker CLI, Python/PATH, and authentication are still required. Real Desktop GUI end-to-end operation is not certified |
| Claude Desktop, Chat | Ignores plugin hooks, native agents, and plugin-bundled local command MCP. A separate local `.mcpb` writer extension is proposed, not shipped |
| VS Code, current Copilot harness | Portable root `mcp.json` and quoted hook paths are provided. Windows spaced-path hook execution has offline coverage; actual GUI discovery/execution and read aliases remain unvalidated |
| VS Code, older Local harness | Different payload contracts; not supported by the current adapters |
| Cowork, remote, cloud, WSL, containers | Conditional/unvalidated; local installation and authentication do not establish support in another execution environment |

### Claude plugin security-scan caution

The caution banner is a **Warn** scan result, not a plugin-format compatibility
failure or a finding that the plugin is malicious. Claude says Warn means it
could not fully verify the uploaded content; it is not guaranteed to disappear
after metadata or code changes. This plugin intentionally includes hooks that
run local Python commands and a local graph MCP server. Eligible full-file reads
may receive a host-native quick-reader recommendation. The separate
bulk-reader skill and explicit worker routes may invoke the authenticated
Claude Code worker CLI. Review these
behaviors and the source before enabling the plugin. A Chat-only package without
hooks or the local MCP server would have fewer automatic capabilities, but would
not provide Auto Router's read-routing or graph features.

The packaged plugin exposes `code-review-graph` plus an experimental local stdio `auto-router-writer` MCP server (`scripts/run_writer_server.py`) and CLI staging workflow (`auto-router stage`, `auto-router preview <artifact_id>`, `auto-router apply <artifact_id> --approve`, `auto-router status`, or `--stage` on `execute` / `bulk_write`). Staged artifacts live outside the repository under `~/.cache/auto-router/staging` with no-clobber publication by default. There is still no Claude Desktop `.mcpb` extension or live Desktop/VS Code GUI certification; see the
[proposed Desktop/VS Code staged-writer architecture](docs/architecture/desktop-vscode-staged-writer.md)
for the acceptance gates.

## Requirements

- A current GitHub Copilot CLI and/or Claude Code CLI with plugin support
- Authenticate the CLI used by your host:

```text
copilot login
```

For Claude Code, run `claude auth login` and complete its authentication.

- Python 3.10 or later
- PyYAML for the routing registry and worker profile configuration:

```powershell
python -m pip install pyyaml
```

No `AUTO_ROUTER_API_KEY` or `AUTO_ROUTER_API_URL` is required. Worker access is provided by the authenticated CLI selected for the request.

GUI sign-in alone does not establish standalone CLI authentication. See the
[official Claude platform support matrix](https://claude.com/docs/plugins/platform-support.md)
for host-level capabilities; the support table above describes this plugin's
validation limits.

- Optional: the bundled `code-review-graph` MCP server starts through `scripts/run_graph_server.py` (`.mcp.json` for Claude Code, portable root `mcp.json` for current Copilot clients). It reuses a `code-review-graph` already on your `PATH`; otherwise it runs the pinned `code-review-graph==2.3.9` via `uvx` (or `pipx run`). With neither [`uv`](https://docs.astral.sh/uv/) nor an existing install the plugin still works; knowledge-graph routes use their primary-model fallback. When `AUTO_ROUTER_AUTO_GRAPH_SYNC` is enabled (the default), MCP startup and prompt hooks schedule non-blocking background `code-review-graph update` refreshes on stale repositories; you can also run diagnostics and sync manually or chain git hooks:

```bash
auto-router doctor --fix
auto-router graph install-hooks
```

Pass the intended workspace's absolute `repo_root` when calling graph tools: portable servers default to the plugin directory, not necessarily your workspace.

If no graph executable or installer is available, a process cannot start, or the
server exits unsuccessfully, the graph launcher returns a nonzero status and
explicit diagnostics on stderr. It does not report successful graph startup or
write fallback output to MCP stdout. Only the graph server is unavailable;
other plugin features remain usable, and routing's existing primary-model
fallback is unchanged. This startup check does not require an existing
repository graph database; build/update that graph separately before querying.

## Install

### Recommended (Homebrew on macOS, `uvx` / `pip` on Windows & Linux)

No `pip install pyyaml` or shell-script downloads are required.

**macOS (Homebrew)**:

```bash
brew install vishalneelkant/tap/auto-router
auto-router install
```

**Windows / Linux / macOS (`uvx` or `pip`)**:

```bash
uvx --from git+https://github.com/vishalneelkant/auto-router.git auto-router install
```

Or with standard `pip`:

```bash
pip install --user git+https://github.com/vishalneelkant/auto-router.git
auto-router install
```

### Codex desktop and CLI

The repository includes a Codex plugin manifest and local marketplace entry.
From a clone of the repository, add the marketplace, open the plugin browser,
install Auto Router, and start a new session:

```text
codex plugin marketplace add .
/plugins
```

Review and trust the Auto Router prompt hook in Codex before enabling it. The
Codex package exposes the repository skills and local `code-review-graph` MCP
server. The server needs Python and either an installed `code-review-graph`,
`uvx`, or `pipx`; build or refresh the graph in the target repository before
using graph results. Codex recommendations are advisory and do not switch the
selected model. The Codex hook does not intercept full-file reads, and the
bulk-writer skill invokes Copilot or Claude CLI workers rather than a Codex
worker.

The local stdio graph server and lifecycle hook require Codex to run on the
desktop. Hook scripts must be available in the same local environment, and
Codex asks you to review and trust bundled hooks before they run.

Installation requires explicit repository read access and appropriate GitHub
authentication, including organization SSO authorization where required.
Enterprise membership alone does not grant access.

### GitHub Copilot CLI

The installer clones the repository through Git. Use Git, GitHub CLI (`gh`),
Copilot CLI, and a GitHub account with repository read access. Run these commands
in a normal PowerShell window as the same Windows user who runs Copilot; do not
switch to an elevated Administrator window.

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

If installation reports `Cannot prompt because user interactivity has been
disabled`, run `gh auth login` and `gh auth setup-git` as the same Windows user,
then confirm `git ls-remote` succeeds. For `Access is denied (os error 5)`, check
`copilot plugin list` first: installation may have succeeded. Restart the host
if listed; otherwise close it and investigate the reported folder permissions
with your administrator. Do not routinely delete caches or run as Administrator.

When migrating from the former `copilot-router` plugin embedded in
`vpt-viewpoint-e2e`, uninstall it first to avoid duplicate hooks:

```powershell
copilot plugin uninstall copilot-router
```

### VS Code Copilot (experimental, unverified)

VS Code's current Copilot harness supports agent plugins and discovers plugins
installed by Copilot CLI. The read adapter accepts `read_file` and `readFile`
with `filePath`, `startLine`, and `endLine`; this compatibility has fixture
coverage only, not live GUI validation. Worker failure allows the original read.
Discovery does not certify activation or MCP connectivity. Root `mcp.json`
provides one typed stdio graph server, and both Copilot shell hooks quote script
paths. Copilot clients use fixed Agent Plugins discovery rather than a root
manifest `mcpServers` field; Claude keeps its separate configuration. Older
Copilot versions without Agent Plugins support are not newly certified by these
changes.

For a working-copy smoke test, use **Chat: Install Plugin from Source** in VS
Code and select the local plugin folder. Review installation, trust and reload
prompts yourself; do not copy files into an installed plugin cache. A CLI
`plugin update` fetches the installed source and does not establish that local,
uncommitted changes are active.

Before reporting limited GUI certification:

1. Select the **Copilot** session target. In Agent Customizations, verify the
   active plugin source and only one enabled Auto Router copy.
2. Confirm one `userPromptTransformed` and one `preToolUse` hook from that copy.
   Check for additional user/workspace hook registrations before enabling more.
3. Inspect the GUI MCP server source and confirm one plugin graph registration.
   Invoke `list_graph_stats_tool` with the workspace's absolute `repo_root`;
   a result from a previously configured server is not proof of plugin discovery.
4. In a fresh chat, request a small summary without delegation and a bounded
   file read. Confirm the prompt transformation and allowed read in host hook
   diagnostics, not only synthetic script output. Do not trigger a bulk worker.

Current local evidence: Windows PowerShell spaced-path hook execution passes
offline tests. In a guided actual-GUI check, the user confirmed Auto Router is
listed and enabled from the local working copy and one `code-review-graph`
entry is attributed to that source. This is user-observed discovery evidence,
not automated UI certification. Hook discovery could not be inspected; GUI MCP
invocation and hook execution remain unverified. Live worker generation is
outside this smoke test; these checks do not certify full VS Code worker
support or the proposed writer service.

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

## Update

Installed copies do not automatically follow working-tree edits. After a
reviewed release is available, update the installed source and restart the host:

```powershell
copilot plugin update auto-router
claude plugin update auto-router@auto-router-marketplace --scope user
```

Use the command for your installed host/source. Do not patch installed cache
files as the source of truth.

## Quick Start

1. Install for your CLI host, authenticate its worker CLI, and restart the host.
2. Open the **target repository**, not the plugin checkout, for normal work.
3. Ask a focused question. Native guidance may recommend an agent; sufficiently
   large full-file reads recommend the native quick-reader when estimated
   parent-context savings are positive. Bounded and smaller reads stay normal.
4. For predictable generation, explicitly invoke bulk-writer with real
   references and targets (see [Delegated Writes](#delegated-writes)). Review,
   apply, and validate candidates yourself; no worker writes source files.
5. Inspect `router_gain.py` from the plugin checkout for observed usage and
   estimates, not a guarantee of savings.

Automatic writer recommendations are optional and off by default. Manual
wrapper calls do not require enabling them, but still must pass eligibility
checks.

## Plugin Layout

```text
.
|-- plugin.json
|-- .claude-plugin/plugin.json
|-- agents/                         # Claude native profiles
|-- com.github.copilot/             # Copilot hooks and native profiles
|-- hooks/hooks.json                # Claude hooks
|-- skills/
|   |-- bulk-reader/SKILL.md
|   `-- bulk-writer/SKILL.md
|-- config/
|   |-- capabilities.yaml
|   `-- model_pricing.yaml
|-- router/                         # Policy, dispatch, validation, reporting
|-- scripts/                        # Wrappers, hooks, gain report, migration
|-- workers/                        # CLI backends and model profiles
|-- tests/
`-- evals/
```

For local development, invoke either host from the target workspace using the
absolute checkout path:

```powershell
copilot --plugin-dir "C:\path\to\auto-router"
claude --plugin-dir "C:\path\to\auto-router"
```

The native hooks cover Copilot's `view` and Claude Code's `Read`. Small files and
targeted line ranges are left to the host. The automatic hook adds a
conservative **7,000 estimated source-token** threshold before recommending
the native reader; line count alone no longer routes small files. Explicit
`bulk-reader` CLI routes retain their configured 350-line, 3-file, or
7,000-token size gates and 1,000-token minimum. Risk and other eligibility
checks still apply.

## Routing Engine

Run these development commands from the plugin checkout; substitute real source
paths. For another repository, invoke a wrapper from that workspace; the writer
examples also set explicit `--cwd`.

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

## Native Full-File Read Guidance

When either host's pre-tool hook detects a qualifying full-file read, it
estimates parent-context tokens avoided after reserving a 256-token summary and
the recommendation text. Only a positive estimate causes the hook to deny the
full-file read and recommend the host-native `quick-reader` agent. The host
decides whether to delegate, and the message asks for a concise summary with
line references; targeted reads remain available for exact details. Native
agent usage is not observable by the hook, so this estimate is not a guarantee
of end-to-end token savings.

The pre-tool hook does not invoke a worker CLI subprocess. If the estimate is
unknown or non-positive, or if the router encounters an error, the original
read is allowed. Copilot events use `toolName: "view"` and `toolArgs`; Claude
Code events use `tool_name: "Read"` and `tool_input.file_path`. Explicit router
CLI commands and other worker routes remain available separately.

## Automatic Native Profile Guidance

Prompt hooks can recommend a native subagent profile for clear, low-risk
delegated work. For this guidance, the host remains the orchestrator: Auto
Router does not start a second CLI process, replace native delegation, or call a
classifier model. The bulk skills are separate CLI-backed execution paths.

Native profile guidance is enabled by default. The shared prompt-guidance switch
below also disables opt-in writer recommendations, but not read hooks or explicit
wrapper calls:

```powershell
$env:AUTO_ROUTER_AUTO_SELECTION_ENABLED = "false"
```

With guidance enabled, focused reads can select `quick-reader`, bounded
implementation can select `standard-worker`, and substantial non-debugging
analysis can select `deep-investigator`. Claude profiles set model and effort
(`haiku/low`, `sonnet/medium`, `opus/high`). Copilot profiles set model only
(`gpt-5-mini`, `gpt-6-luna`, `claude-sonnet-4.6`); they do not change the user's
`autoTier` or other global settings. These are native-agent profile settings,
not worker model overrides. Explicit model choices remain authoritative.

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

No manual forwarding is needed for hooked reads. To run a read directly through
the router with a custom question, save an event above as `hook-event.json`,
replace its illustrative path with a real absolute file path, and pass it on
standard input from the plugin checkout:

PowerShell:

```powershell
Get-Content -Raw -LiteralPath .\hook-event.json | python .\router\cli.py execute --request-file - --question "<the user's current task/question>"
```

Bash:

```bash
python3 ./router/cli.py execute --request-file - --question "<the user's current task/question>" < hook-event.json
```

For direct CLI use, consume the validated result or fallback. When a pre-tool
hook recommends the native reader, do not retry the full-file read; use the
native agent or request targeted lines.

### Deterministic routes

| Route | Typical selection |
| --- | --- |
| `bulk-reader` | Low-risk read/search/review meeting size/context gates, including the 1,000-token minimum |
| `bulk-writer` | Low/medium-risk repetitive generation with real references, within input and output limits |
| `knowledge-graph` | Structural search, callers, dependencies, impact, architecture |
| `parallel-agents` | Two or more explicitly independent work items |
| `primary-model-fallback` | Ambiguous, debugging, precise-edit, sensitive, binary, high-risk, or unmatched work |

Thresholds, timeouts, result schemas, risk ceilings, and execution kinds are configured in `config/capabilities.yaml`.

The skill descriptions advertise these activation cases to the host. The
automatic read hook is separate: it only recommends the native quick-reader for
qualifying full-file reads and does not invoke a worker or `bulk-writer`.

## Delegated Reads

Invoke the installed wrapper by absolute plugin path from the target workspace.
Replace example paths with files that exist; a small request can fall back to
normal reading rather than starting a worker.

Unix/macOS:

```bash
cd /path/to/target-repository
bash "/path/to/auto-router/scripts/bulk_read.sh" \
  --question "Explain the request flow" \
  --paths src/service.py src/client.py
```

Windows PowerShell:

```powershell
Set-Location 'C:\path\to\target-repository'
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\path\to\auto-router\scripts\bulk_read.ps1" `
  --question "Explain the request flow" `
  --paths src\service.py src\client.py
```

The script creates a routed request. If eligible, the dispatcher selects the `bulk-reader` logical profile, checks the cache, invokes the selected worker CLI, validates the summary schema, and emits a `worker` result. Pass `--worker-backend claude_code_cli` to either wrapper to use Claude Code; the default remains `copilot_cli`.

The router keeps each worker prompt below the practical command-line limit (`AUTO_ROUTER_MAX_PROMPT_CHARS`, default 24000, clamped to 4000-30000). Large summary requests are split into line-aware chunks that each carry the question, file path, and line range; the chunk summaries are then merged by one worker reduce pass (with a deterministic merge if that pass fails). Generation requests that cannot be packaged safely return a typed fallback instead of silently truncating references.

### Windows PowerShell execution policy

Windows execution policy can block unsigned `.ps1` scripts. The example uses a
per-invocation bypass; it does not change persistent policy. The read hooks
invoke Python directly and do not require this PowerShell bypass.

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

Validated worker results are cached by schema/capability version, normalized
request metadata, repository identity, working marker, and file content hashes.
The output cache does not persist raw source inputs or prompts, but cached
results can contain summaries or generated content. Sensitive paths and binary
inputs bypass delegation and caching. Eligible delegation sends task context
and references to the selected authenticated CLI; local caching is not a
guarantee that source stays on the machine.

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

The report uses a detected or explicitly supplied parent model for baseline
pricing. Detection order: `AUTO_ROUTER_PARENT_MODEL`, a `model` field in the hook
event, the Claude transcript, `~/.copilot/config.json`, then the prompt hook.
When none identifies the model, the configured baseline is used and labeled as
assumed. This is accounting metadata, not a change to the worker or parent model,
and does not prove actual billing.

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
Set-Location 'C:\path\to\target-repository'
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\path\to\auto-router\scripts\bulk_write.ps1" `
  --cwd "C:\path\to\target-repository" `
  --question "Generate repetitive boilerplate tests FirstTest for <behavior A> and SecondTest for <behavior B>, matching the reference style." `
  --paths tests\ExistingTest.java `
  --targets tests\FirstTest.java tests\SecondTest.java
```

Unix/macOS:

```bash
cd /path/to/target-repository
bash "/path/to/auto-router/scripts/bulk_write.sh" \
  --cwd "/path/to/target-repository" \
  --question "Generate repetitive boilerplate tests FirstTest for <behavior A> and SecondTest for <behavior B>, matching the reference style." \
  --paths tests/ExistingTest.java \
  --targets tests/FirstTest.java tests/SecondTest.java
```

Replace the example question with concrete behaviors and constraints; the
wrapper does not fill in missing requirements.
For Claude append `--worker-backend claude_code_cli`; this requires a standalone,
authenticated Claude CLI. Copilot is the default.
Reference paths must exist; target paths are repository-relative and may be new.
Forward the recommendation's `--request-id` to correlate its lifecycle.
`--parent-model` records a known parent model for accounting, not a worker override.

| Writer wrapper argument | Purpose |
| --- | --- |
| `--question` | Bounded generation task and acceptance constraints |
| `--paths` | Existing input files; the wrapper also uses them as references |
| `--targets` | Exact requested repository-relative output destinations |
| `--cwd` | Target repository, not plugin root |
| `--worker-backend` | `copilot_cli` (default) or `claude_code_cli` |
| `--parent-model` | Parent model accounting metadata only |
| `--request-id` | Correlates recommendation and execution lifecycle |

With targets, `payload.worker_output` is
`{"schema_version":1,"kind":"candidate_batch","artifacts":[{"target":"...","content":"...","language":"..."}]}`.
The batch must match the requested target set exactly. The entire batch is
rejected if it is incomplete, malformed, duplicated, escaping, excluded, has
colliding destinations, or is oversized. Resolved destinations are checked too.
Default limits are three reference files / 200 input lines / approximately 4,000 input tokens,
and independently three output artifacts / 16,000 response characters
(`config/capabilities.yaml`). Generation prompts are never split into independent
reader-style chunks. Without targets, the legacy single `candidate_code`
contract remains supported.

Review generated output, apply it through the primary agent, and run the narrowest relevant test or compiler check. Do not use bulk-writer for debugging, security-sensitive code, migrations, deployments, or architectural decisions.

Router-gain now shows writer usage even when there are no executions and
distinguishes recommendations, attempts, fallbacks, validated generation, and
cache reuse. Default reports incorporate writer lifecycle telemetry; a custom
metrics file needs an explicit `--telemetry-file` to merge that evidence.
Writer credit/net savings are **N/A** without a matched direct-generation
baseline and parent review/application cost evidence. CLI token estimates and
configured pricing are not exact billing.

No equal-quality end-to-end writer savings have been established. A successful
generation on one host does not certify another host or establish net savings.
The staged-artifact proposal does not change the released handoff: the parent
still receives candidate content and applies it itself.

## Configuration and troubleshooting

| Setting | Effect |
| --- | --- |
| `AUTO_ROUTER_AUTO_SELECTION_ENABLED=false` | Disables native and writer prompt recommendations, not read hooks or explicit wrapper calls |
| `AUTO_ROUTER_WRITER_SELECTION_ENABLED=true` | Opts into writer recommendations only; does not grant eligibility |
| `AUTO_ROUTER_WORKER_BACKEND` | Session default for direct worker requests |
| `AUTO_ROUTER_BULK_READER_MODEL` | Overrides the reader profile model for the selected backend |
| `AUTO_ROUTER_PROMPT_CONTEXT_ENABLED=false` | Disables local prompt-context capture |
| `AUTO_ROUTER_PARENT_MODEL` | Supplies parent accounting metadata |
| `AUTO_ROUTER_CACHE_DISABLED`, `AUTO_ROUTER_CACHE_BYPASS` | Controls cache use without deleting stored state |

Set environment variables before starting the host. Detailed cache, prompt,
concurrency, and metrics controls are described in their sections.

| Symptom | Check or next step |
| --- | --- |
| Repository clone/install fails | Confirm explicit read access, `gh auth status`, SSO, and `git ls-remote` |
| Worker unavailable or authentication expired | Check Python/PyYAML and selected CLI on the actual host's PATH; renew with `copilot login` or `claude auth login` |
| Full-file read remains normal | May be below the automatic hook's 7,000-token threshold, ineligible, or fail the net-savings estimate; inspect telemetry rather than forcing delegation |
| Native reader recommendation replaced a read | Decide whether to delegate; otherwise request targeted lines instead of retrying the full-file read |
| Writer falls back | Check references, risk, generation-only scope, exact targets, and independent input/output bounds |
| PowerShell blocks a wrapper | Use the per-invocation `-ExecutionPolicy Bypass -File` example, not a persistent policy change |
| GUI plugin discovery or hooks fail | Check active harness, plugin source, duplicate registrations, runtime PATH and host diagnostics using the smoke checklist; portable packaging does not establish actual GUI certification |
| Gain shows N/A or unpriced models | Supply known accounting metadata/pricing; missing evidence is not zero cost |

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

## Contributor verification

Run the existing offline checks from the repository root:

```powershell
python -m unittest discover -s tests -p "test_*.py"
node .\tests\test_dashboard_js.cjs
python .\evals\run_evals.py --quiet
```

Worker tests mock subprocess execution for both backends. The hook-command
regression test runs real scripts through PowerShell on Windows or Bash on
Linux from a temporary plugin path containing spaces, with a child-process
guard that fails the test on attempted worker execution. These tests do not
consume CLI quota or send source files to an external API. CI runs the suite on
both Windows and Linux; configuring a job is not evidence that it has run.

The offline evaluation also checks profile selection and host mappings,
high-risk/debug/ambiguous fallback, explicit model overrides, opt-out behavior,
and estimated net credit/token savings with prompt-hint token overhead. These
are synthetic/offline checks, not GUI certification or evidence of live
equal-quality savings. No separate build or lint tooling is configured in the
current CI.

## Usage and gain reporting

Each successful delegation records an estimated event in:

```text
%USERPROFILE%\.auto-router\metrics.jsonl
```

Override the location for a session or test:

```powershell
$env:AUTO_ROUTER_METRICS_FILE = "$PWD\router-metrics.jsonl"
```

### Savings dashboard

The dashboard is a static HTML/CSS/JavaScript page and does not need a local web
server or browser packages. `auto-router --gains` reads
`AUTO_ROUTER_METRICS_FILE` or the usual `~/.auto-router/metrics.jsonl`, optional
`AUTO_ROUTER_TELEMETRY_FILE` or `~/.auto-router/telemetry.jsonl`, and the bundled
`config/model_pricing.yaml`. It opens a generated static snapshot under
`~/.auto-router/dashboard/` (or under `dashboard/` beneath the configured
`AUTO_ROUTER_DATA_DIR`).
The snapshot contains the selected local history, stays on this device, and is
not uploaded; do not share the generated HTML file.

If no history is available, the dashboard shows an empty state instead of
inventing values. The metrics, telemetry, and pricing file pickers remain
available to load another report. Opening `router/static/index.html` directly
also uses those pickers as a fallback; browsers do not allow a static page to
read arbitrary local files automatically. The browser reads selected files
locally and reports unsupported or malformed pricing input instead of guessing.

```powershell
auto-router --gains
```

The dashboard graphs estimated credits saved by calendar month, combining the
same month across years in January–December order. Displayed values use the
configured model rates; the **$0.01 USD per credit** conversion is informational.
Results are estimates, not verified or invoiced billing. Missing metrics, unpriced
models, incomplete token data, and malformed lines are reported as data-quality
warnings rather than treated as zero savings.

View an `rtk gain`-style summary:

```powershell
python .\scripts\router_gain.py
```

Filter the report or emit machine-readable output:

```powershell
python .\scripts\router_gain.py --profile bulk-reader --since 7d
python .\scripts\router_gain.py `
  --parent-model "<known-parent-model-id>"
python .\scripts\router_gain.py --json
```

For a custom metrics file, explicitly include the matching lifecycle telemetry:

```powershell
python .\scripts\router_gain.py `
  --metrics-file "C:\path\to\router-metrics.jsonl" `
  --telemetry-file "C:\path\to\telemetry.jsonl" `
  --json
```

Default reports merge writer lifecycle automatically and show a writer row even
with zero use. Recommendations, attempts, validated generation, output-cache
reuse, and fallbacks are different events. Writer generation is not reader
compression: writer credit/net savings remain **N/A** without a matched direct
generation baseline and parent review/application evidence.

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

For reader summaries, net token savings compare source tokens against worker
input/output plus the returned summary and include cache-hit records. The cache row's estimated worker
tokens avoided is shown separately; adding that estimate again to net savings
would double-count cache hits.

The reader credit estimate uses:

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

Token counts remain available as diagnostics. For reads, the report separates
primary context reduction from whole-system usage:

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

Estimated counts use a rough four characters per token. Actual CLI-reported
usage, those estimates, configured-price calculations, and provider billing are
not interchangeable. A reduction in parent context can coexist with higher
whole-system usage because the worker is an additional CLI session.
Failed attempts that terminate through a subprocess timeout may have consumed
tokens that the local process cannot observe, so reported net savings can be
optimistic when timeouts occur.
Credit results are also estimates: they depend on the configured rates and the
telemetry fields available for each event. They do not guarantee the exact
credits charged by either provider.

## Limitations

- Nested workers are additional Copilot CLI or Claude Code CLI processes and may consume additional quota.
- Context usage is estimated when the parent does not supply an explicit percentage.
- Bulk-writer never applies source files; parent review, application, and validation are required.
- Bash wrappers require Bash. Prefer PowerShell on Windows; a shell example does not certify WSL/remote host integration.
- Host-action results require the parent agent to invoke graph tools or subagents.
- A live worker smoke test requires an existing login for the selected CLI and available model identifiers.

To disable a session-only plugin, omit `--plugin-dir` from the host invocation.
For installed plugins, use the host's plugin management.

## See Also

- [Desktop/VS Code staged-writer architecture](docs/architecture/desktop-vscode-staged-writer.md)
  — proposed future interfaces and acceptance gates, not shipped writer tools.
- [Capability policy](config/capabilities.yaml) — configured thresholds, budgets,
  risk ceilings, and execution kinds.
