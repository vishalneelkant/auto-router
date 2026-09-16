# Copilot Router

Copilot Router is a context-aware GitHub Copilot CLI plugin. It makes deterministic routing decisions from task risk, operation, file size, estimated context use, references, and independent task count. It can delegate bounded work to authenticated worker models or return structured actions for the parent Copilot session.

## Requirements

- GitHub Copilot CLI 1.0.83 or later
- An authenticated Copilot CLI session:

```text
copilot login
```

- Python 3.10 or later
- PyYAML for `workers/resolver.py`:

```powershell
python -m pip install pyyaml
```

No `COPILOT_ROUTER_API_KEY` or `COPILOT_ROUTER_API_URL` is required. Model access is provided by the authenticated Copilot CLI.

## Plugin Layout

```text
copilot-router/
├── plugin.json
├── skills/
│   ├── bulk-reader/SKILL.md
│   └── bulk-writer/SKILL.md
├── com.github.copilot/hooks/hooks.json
├── config/
│   ├── capabilities.yaml
│   └── model_pricing.yaml
├── router/
│   ├── contracts.py
│   ├── registry.py
│   ├── context.py
│   ├── policy.py
│   ├── dispatcher.py
│   ├── validation.py
│   ├── cache.py
│   ├── telemetry.py
│   ├── classifier.py
│   └── cli.py
├── scripts/
│   ├── bulk_read.sh
│   ├── bulk_write.sh
│   ├── bulk_read.ps1
│   ├── bulk_write.ps1
│   └── check_file_size.py
├── workers/
│   ├── profiles.yaml
│   └── resolver.py
└── tests/
```

Load the plugin for a local session:

```powershell
copilot --plugin-dir .\copilot-router
```

The hook is intentionally limited to the `view` tool. Small files and targeted line ranges are allowed. Full-file reads are evaluated by the shared policy engine; the default bulk-read gate is above 350 lines, at least 3 files, or approximately 7000 tokens.

## Routing Engine

Route a task without executing it:

```powershell
python .\copilot-router\router\cli.py route `
  --operation search `
  --risk low `
  --intent "Find callers and dependency impact" `
  --paths .\src\Service.java
```

Route and execute the selected action:

```powershell
python .\copilot-router\router\cli.py execute `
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

### Deterministic routes

| Route | Typical selection |
| --- | --- |
| `bulk-reader` | Large or multi-file read, search, or review |
| `bulk-writer` | Low/medium-risk repetitive generation grounded by references |
| `knowledge-graph` | Structural search, callers, dependencies, impact, architecture |
| `parallel-agents` | Two or more explicitly independent work items |
| `primary-model-fallback` | Ambiguous, debugging, precise-edit, sensitive, binary, high-risk, or unmatched work |

Thresholds, timeouts, result schemas, risk ceilings, and execution kinds are configured in `config/capabilities.yaml`.

## Delegated Reads

Unix/macOS:

```bash
bash ./copilot-router/scripts/bulk_read.sh \
  --question "Explain the request flow" \
  --paths src/service.py src/client.py
```

Windows PowerShell:

```powershell
.\copilot-router\scripts\bulk_read.ps1 `
  --question "Explain the request flow" `
  --paths src/service.py src/client.py
```

The script creates a routed request. If eligible, the dispatcher selects the `bulk-reader` logical profile, checks the cache, invokes Copilot CLI, validates the summary schema, and emits a `worker` result.

The router keeps each Copilot prompt below the practical command-line limit. Large summary requests are split into independently validated chunks and combined; generation requests that cannot be packaged safely return a typed fallback instead of silently truncating references.

Large summary chunks are executed with bounded concurrency (four worker
processes by default) to avoid serial Copilot CLI startup latency. Override
the limit for a controlled experiment with
`COPILOT_ROUTER_WORKER_CONCURRENCY`; values above eight are capped.

## Knowledge Graph and Parallel Agents

These routes execute in the parent Copilot host, not in nested workers. A `host_action` result contains the query, paths, suggested graph operations, or independent task descriptions. The parent invokes the appropriate `code-review-graph` tools or agents and remains responsible for merging and verifying results.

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
%USERPROFILE%\.copilot-router\cache
```

Relevant settings include `COPILOT_ROUTER_CACHE_DIR`, `COPILOT_ROUTER_CACHE_DISABLED`, `COPILOT_ROUTER_CACHE_BYPASS`, `COPILOT_ROUTER_CACHE_TTL_SECONDS`, and `COPILOT_ROUTER_CACHE_MAX_BYTES`.

## Telemetry

Routing telemetry is redacted and excludes source, prompts, worker responses, credentials, and secrets. It records route decisions, duration, cache state, retry/validation/fallback outcomes, and token estimates in:

```text
%USERPROFILE%\.copilot-router\telemetry.jsonl
```

`router_gain.py` reports route counts, success and fallback rates, cache hits, validation failures, retries, latency, and token estimates. Existing `metrics.jsonl` events remain supported.

## Classifier Extension

`router/classifier.py` defines a disabled classifier boundary for a later release. Deterministic policy remains authoritative. A future classifier may only suggest a route for eligible low-confidence requests and must meet a configured confidence threshold; failure returns to the parent model.

## Delegated Writes

Bulk-writer is for predictable, reference-based boilerplate only. It returns a schema-validated candidate inside a JSON result; it does not overwrite source files.

```powershell
.\copilot-router\scripts\bulk_write.ps1 `
  --question "Generate a test matching the reference style" `
  --paths tests\ExistingTest.java
```

Review generated output, apply it through the primary agent, and run the narrowest relevant test or compiler check. Do not use bulk-writer for debugging, security-sensitive code, migrations, deployments, or architectural decisions.

## Model Profiles

Profiles are logical capabilities, not provider credentials:

```yaml
profiles:
  bulk-reader:
    models:
      - id: fast
        model: <Copilot-supported-model>
        priority: 1
```

The model identifiers in `workers/profiles.yaml` must be accepted by the installed Copilot CLI and available to the authenticated account. You can override a profile for an experiment:

```powershell
$env:COPILOT_ROUTER_BULK_READER_MODEL = "<Copilot-supported-model>"
```

## Tests

Run the offline tests from the repository root:

```powershell
python -m unittest discover -s copilot-router\tests -p "test_*.py" -v
```

The tests mock Copilot subprocess execution. They do not consume Copilot quota or send source files to an external API.

## Token Usage Estimates

Each successful delegation records an estimated event in:

```text
%USERPROFILE%\.copilot-router\metrics.jsonl
```

Override the location for a session or test:

```powershell
$env:COPILOT_ROUTER_METRICS_FILE = "$PWD\router-metrics.jsonl"
```

View an `rtk gain`-style summary:

```powershell
python .\copilot-router\scripts\router_gain.py
```

Filter the report or emit machine-readable output:

```powershell
python .\copilot-router\scripts\router_gain.py --profile bulk-reader --since 7d
python .\copilot-router\scripts\router_gain.py `
  --parent-model claude-opus-4.8
python .\copilot-router\scripts\router_gain.py --json
```

The default human report is intentionally small: it shows token processing and
credit savings for `bulk-reader`, `bulk-writer`, and the total. Pass the model
the user would have used directly with `--parent-model` (or set
`COPILOT_ROUTER_PARENT_MODEL`) so the comparison is meaningful. Rates are loaded from
`config/model_pricing.yaml` and are expressed as credits per million tokens.
The worker model comes from each metrics event. The direct baseline uses the
parent model recorded in `parent_model`, `primary_model`, or
`primary_model_name`; events without pricing for both models are counted as
unpriced instead of using a silent default.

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
python .\copilot-router\scripts\router_gain.py `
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

These values use the rough estimate of four characters per token. They are not exact Copilot billing or quota measurements. A positive primary reduction can coexist with a positive total token change because the worker is an additional Copilot session.
Failed attempts that terminate through a subprocess timeout may have consumed
tokens that the local process cannot observe, so reported net savings can be
optimistic when timeouts occur.
Credit results are also estimates: they depend on the configured rates and the
telemetry fields available for each event. They do not guarantee the exact
credits charged by a Copilot plan.

## Limitations

- Nested workers are additional Copilot CLI processes and may consume additional quota.
- Context usage is estimated when the parent does not supply an explicit percentage.
- Bulk-writer does not write candidate files automatically.
- Bash scripts require Bash or WSL on Windows; use the PowerShell wrappers on Windows.
- Host-action results require the parent agent to invoke graph tools or subagents.
- A live worker smoke test requires an existing Copilot login and available model identifiers.

To disable the plugin, remove `--plugin-dir .\copilot-router` from the Copilot invocation or disable the installed plugin through Copilot CLI plugin management.
