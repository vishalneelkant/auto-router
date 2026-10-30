# Staged writer architecture for Claude Desktop and VS Code Copilot

## Status and scope

Proposed architecture, validated against current source, official platform
contracts, and local command/payload probes. Runtime implementation and in-app
certification are not complete. Automatic writer recommendations remain opt-in.

The feature is parent-planned generation of Markdown followed by review and
application of a staged artifact, without the parent regenerating its contents.
The same integration can later serve other candidate types. This document also
identifies the existing Auto Router packaging needed by the requested hosts.

Initial scope: one new, reference-grounded `.md` file in a user-authorized local
workspace. Existing-file edits, multifile publication, remote execution, and
autonomous worker writes are outside the first version.

## Support decision

Use one local writer service with thin host adapters. Do not fork the routing or
generation pipeline, and do not treat Claude Desktop as a single runtime.

| Host surface | Delivery path | Activation | Validation status |
|---|---|---|---|
| Claude Desktop, local Code tab | Existing Claude plugin plus proposed writer MCP server | Skill or explicit tool call; existing Claude prompt hook may advise | Plugin architecture supported; local hook payloads pass; real UI generation unverified |
| Claude Desktop, Chat | Separate local MCP desktop extension, distributed as `.mcpb`; optional companion skill | Parent explicitly selects tools/skill | Officially supported integration mechanism; extension/server not implemented or installed |
| Claude Desktop, Cowork | Separate assessment of session-local tools, workspace and execution host | Not included initially | Local MCP depends on the session running on the computer; unvalidated |
| VS Code, current Copilot harness, local workspace | Agent Plugins 1.0 package with portable MCP configuration and Copilot-specific hooks | Skill or explicit tool call; hooks are advisory | Graph packaging and quoted hooks provided; writer MCP absent; GUI discovery/execution unverified |
| VS Code, older Local harness | Separate legacy adapter if later required | Not included initially | Do not assume its payload/output schema matches the shared Copilot harness |
| Remote SSH, WSL, containers, cloud sessions | Install and authorize service/backend in the actual execution environment | Not included initially | Local Windows paths, credentials and plugin installs do not establish remote support |

Desktop Chat ignores plugin hooks, native agent definitions, and plugin-bundled
local command MCP servers. This does not prohibit separately installed local MCP
desktop extensions. Such an extension enables explicit writer tools, not
hook-based interception of every Chat prompt.

VS Code's current documentation supports discovery of plugins installed by
Copilot CLI. Discovery is not proof that the plugin is enabled for the selected
profile/harness, that its MCP servers connect, or that a task uses its tools.

## Existing implementation and gaps

| Area | Reuse | Missing or incompatible |
|---|---|---|
| Generation | Existing dispatcher, configured CLI backends and conservative policy | A host-neutral writer tool facade |
| Candidate format | Versioned `candidate_batch`, exact requested-target matching and output budgets | Persistent immutable artifact IDs and lifecycle |
| Path validation | Existing containment, sensitive-path and collision checks | Authorized workspace handles, publication-time file identity/race handling |
| Application | Session prototype demonstrates hash checks and exclusive creation | Production approval channel, durable receipts, recovery and replay handling |
| Claude plugin | `.claude-plugin\plugin.json`, `hooks\hooks.json`, `.mcp.json` | Writer MCP server; separate Desktop Chat extension |
| Copilot plugin | Canonical root `plugin.json`, portable root `mcp.json`, `com.github.copilot` hooks/agents | Writer MCP registration and actual GUI certification |
| MCP integration | Existing graph server declarations | Graph tools are not writer prepare/review/apply tools |
| Hook commands | Existing host-specific payload adapters and quoted Copilot shell script paths | Actual GUI hook execution evidence |
| Accounting | Generation-specific reporting and worker lifecycle | Complete parent handoff/review/repair and host usage attribution |

Core evidence:

- `router\contracts.py:466-549,615-717`: request and result envelopes.
- `router\validation.py:17-75,142-179`: target checks and candidate batches.
- `router\selection_hook.py`: Claude additional context and Copilot transformed-prompt adapters.
- `scripts\check_file_size.py` and `scripts\check_file_size_claude.py`: separate read-hook payload contracts.
- `plugin.json`, `.claude-plugin\plugin.json`, `.mcp.json`,
  `mcp.json`, and `com.github.copilot\hooks\hooks.json`: current packaging.

The session prototype is not a shipped authorization mechanism. Its orchestration
turns a review result into `approved=True`; a caller-supplied boolean alone does
not establish trusted parent approval.

## Components and data flow

```text
Claude Desktop Code plugin -----+
Claude Desktop Chat extension --+--> local MCP writer facade
VS Code Copilot plugin ---------+         |
                                         v
                              authorized workspace + policy
                                         |
                      +------------------+-----------------+
                      |                                    |
             approved facts/outline               finished Markdown
                      |                                    |
               existing dispatcher                 deterministic stage
                      |
              selected CLI worker
                      |
               validate candidate
                      +------------------+-----------------+
                                         |
                               immutable artifact store
                                         |
                               exact-content parent review
                                         |
                               scoped parent authorization
                                         |
                           deterministic no-clobber publication
                                         |
                            application receipt + phase ledger
```

The parent remains in its existing host session. Do not launch separate
parent-model planner/reviewer CLI sessions as the normal integration strategy.
Workers generate candidates only and receive no approval capability.

When the parent already has finished Markdown, use deterministic staging rather
than paying another model to copy it. Existing CLI wrappers and result envelopes
remain compatible; the MCP facade consumes their candidate result internally.

`generate` returns a small artifact handle and metadata, not the complete
document. `preview` supplies exact content for review. `apply` accepts a handle
and bound approval, never the document body. This avoids returning the body once
as a generation result and again as a preview, or regenerating it in patch
arguments. Reviewing the document still consumes parent input tokens.

## Proposed tool contracts

Names below describe new interfaces; they are not currently available tools.
Use strict versioned schemas, typed errors, and correlated request IDs.

| Tool | Input | Output and effect |
|---|---|---|
| `router_capabilities` | Optional authorized workspace handle | Backend/runtime availability, supported operations and usage completeness; no secrets |
| `writer_prepare` | Workspace handle, relative target, approved facts/outline, real references and constraints | Operation ID, frozen input digest, target-absence/base precondition and limits |
| `writer_generate` | Operation ID and idempotency key | Artifact ID, revision/digest, validation and worker usage; no checkout writes |
| `artifact_stage` | Prepared operation and finished parent-authored Markdown | Same validated staging result, without an LLM call |
| `artifact_preview` | Artifact ID, expected digest and optional bounded range | Exact staged bytes/content, pagination and digest; no authority to publish |
| `artifact_approve` | Reviewed artifact digest, base fingerprint and decision through the authorized parent channel | Short-lived approval receipt scoped to this operation and revision |
| `artifact_apply` | Artifact ID/digest, approval receipt and idempotency key | Durable application receipt and destination hash; no replacement content |
| `writer_status` | Operation ID | Lifecycle, active revision, receipts, typed errors and phase usage |

Preparation freezes requested targets and approved inputs. Store temporary
handoff/reference material outside the checkout; do not create a `reference.md`
inside the user's source tree as a side effect of generation. Preserve existing
reference/risk gates rather than treating an outline or a claimed low-risk flag
as permission to bypass them.

Repairs create new artifact revisions and invalidate old approvals. Route cached
candidates through current validation and fresh approval; output caching must
never reuse authorization.

Resolve the workspace independently of the MCP server's working directory. A
Desktop Code worktree is not necessarily the original checkout, and a VS Code
multiroot workspace requires an explicit authorized root. Convert supported local
file URIs deliberately; do not treat a remote-editor URI as a Windows path.

### Publication and authorization

- Configure allowed workspaces through trusted host/user configuration. Treat
  MCP roots, client identity fields and model-supplied paths as hints, not grants.
- Bind the manifest to operation/revision, canonical repository/worktree identity,
  normalized target, frozen-input digest, exact output hash, base state and expiry.
- For the new-file MVP, require target absence at approval and publication.
  Existing-file support later requires an expected content/base hash.
- Require an explicit apply request from an authorized parent connection.
  Worker recommendations, quality scores, and `approved: true` in generated data
  cannot authorize publication. Where human confirmation is required, validate
  the host confirmation/approval integration rather than assuming MCP tool hints
  enforce it.
- Keep approval capabilities outside worker prompts, environments and tools.
  Do not identify a trusted parent solely by a caller-provided `host` or `role`.
- Publish a complete file with crash-safe, no-clobber semantics. The prototype's
  direct streaming to the final pathname is not sufficient production recovery.
- Recheck path containment and Windows aliases/reparse points at publication.
  Preflight validation alone does not eliminate filesystem races.

For the local stdio MVP, each host launches its own service instance with one
parent connection and user-configured workspace grants. The service assigns the
connection identity; a model cannot choose it. After preview, a server-issued
review challenge binds that connection to the artifact digest. Approval consumes
the challenge and produces a scoped receipt. Disconnect, expiry, content changes
or base-state changes invalidate unapplied approval. Workers receive neither the
connection nor the challenge and cannot launch a nested writer facade.

This establishes an explicit authorized-parent action, not proof that a human
clicked an approval button. If policy requires human confirmation, a verified
host approval integration must provide it; do not accept a model-supplied
`human_approved` field. Challenge delivery also cannot prove that a model actually
understood the content: semantic review remains a parent responsibility.

States include `prepared`, `generating`, `staged`, `rejected`, `approved`,
`applying`, `applied`, `failed`, `stale`, `expired`, `cancelled`, and
`recovery_required`. Identical idempotency keys return recorded results; changed
inputs conflict. Reconcile uncertain publication instead of blindly rerunning it.

## Host packaging and execution boundaries

### VS Code Copilot

The portable root `mcp.json` now uses the Agent Plugins MCP schema with a typed
stdio graph server. Add the proposed writer server there without replacing the
graph entry. Copilot-specific hooks/agents remain under `com.github.copilot`.
The unsupported root manifest `mcpServers` field and its obsolete Copilot-only
config have been removed; Claude retains `.mcp.json`. Preserve supported CLI
discovery and avoid duplicate registrations. Pass the intended workspace's
absolute `repo_root` to graph tools rather than relying on the portable server's
default plugin-directory working directory.

Use `${PLUGIN_ROOT}` for packaged files and `${PLUGIN_DATA}` for persistent
writable state where provided by this format. Quote shell command paths or use a
verified argument-array invocation. Never hardcode an installed cache version.

Target the current Copilot harness explicitly. `userPromptTransformed` is a
documented mutation event; do not replace it with `userPromptSubmitted` and assume
command output rewrites the prompt. Legacy Local hooks have separate contracts.
Plugin settings, workspace trust, enterprise policy and tool approval remain
host-controlled; architecture validation must not silently change them.

### Claude Desktop

For local Code, add the writer server to the Claude plugin's `.mcp.json` and
retain Claude-specific root variables and hook output schemas.

For Chat, package the same service as a separately installable `.mcpb` desktop
extension. Respect extension allowlists and organization policy. A CLI-only
plugin installation does not install that extension or add it to the account.
Do not advertise prompt hooks or native agents on Chat.

The shared core is Python. Desktop extension packaging must explicitly provide
or check its Python/dependency runtime; Desktop's bundled Node environment does
not imply bundled Python. Select a stable extension-local launcher, not a path
into the Claude Code version cache.

### Backend isolation and availability

The service invokes existing host-authenticated CLI backends; it does not call an
undocumented Desktop/VS Code model API or require a new provider API key.
GUI sign-in does not prove that the standalone worker CLI is authenticated.
Check executable visibility and authentication in the actual service environment.

MCP stdio must contain only protocol messages. Capture worker stdout/stderr,
disconnect child stdin from the service's protocol pipe, and keep diagnostics on
stderr. Suppress nested routing and writer-server activation in worker processes;
do not expose the parent's MCP connection or approval capabilities to workers.

Define timeouts, cancellation and pending-operation recovery. Retain the operation
ID when a tool connection times out; query status instead of repeating a paid
generation. Negotiate progress support and account for extra parent status turns.
Do not start remote/cloud execution using local paths or silently switch backend.

## Cost and quality accounting

Record each attempt and phase: preparation/handoff, worker generation, review,
approval/application, repair/re-review, fallback and recovery. Include actual
resolved model/backend, regular/cache-read/cache-write/output usage, reasoning
provenance, reported credit completeness, latency, request/artifact IDs, quality
decision and application receipt. Do not double-count reasoning already billed
inside reported output.

Separate actual CLI meters, configured-price estimates and unknown usage.
Provider caching and router output-cache reuse are different events. Keep failed
attempts and eventual parent fallback in totals. Telemetry contains metadata,
hashes and counts, not document bodies.

MCP does not inherently expose the GUI parent model's token usage or billing.
Worker usage alone cannot establish total savings. If parent handoff/review/
application usage is unavailable, report end-to-end savings as unknown rather
than zero-cost parent work.

The prior concise CLI pilot spent 8.854 reported credits direct versus 6.138
routed, but only the direct document passed the shared quality gate. This is not
equal-quality savings. Parent handoff/review represented 95.26% of routed spend.
Neither platform support nor artifact staging changes this quality/cost gate.

## Validation evidence and acceptance gates

The original architecture validation used synthetic, non-sensitive fixtures and
no generation calls. It did not launch a Desktop or VS Code chat session. The
following table records those historical probes, not the current package state.

| Check | Result | What it establishes |
|---|---|---|
| VS Code executable | Version 1.143.1 | Installed editor version only |
| Copilot extension/harness inventory | CLI listed no matching extensions | Active IDE profile/provider remains unverified |
| Claude CLI auth status | `loggedIn=false` | Claude worker live generation is blocked |
| Current package MCP discovery preflight | Root `mcp.json` absent | Documented portable MCP packaging gap |
| PowerShell parser with spaced plugin root | Script path split into arguments | Current Copilot hook commands need path-safe invocation |
| Two prompt-adapter probes | Passed | Direct script output has expected Copilot/Claude shape |
| Three Copilot and one Claude bounded-read probes | Passed | Synthetic native payloads preserve bounded reads; no routed-read success implied |
| Existing hook/selection/manifest tests | 28 passed | Current covered code behavior, not GUI certification or portable MCP discovery |

Subsequent graph-packaging remediation adds root `mcp.json` with one typed stdio
entry and quotes both Copilot shell hook paths. The local Windows regression run
completed 221 unit tests successfully (one skipped), including actual declared
PowerShell hook commands under a temporary path containing spaces, and all 37
offline evaluations passed. Child-process guards assert that these hook probes
do not launch workers. The Linux/Windows CI matrix is configured; its hosted
results are not established by this local run.

VS Code 1.144.0 and Copilot CLI 1.0.105 were observed during remediation.
In a subsequent guided actual-GUI check, the user confirmed the local working
copy is listed and enabled, with one `code-review-graph` entry attributed to
that plugin. These are user observations, not automated UI certification:
Windows accessibility exposed no inspectable plugin controls. Hook discovery
could not be inspected; GUI graph invocation and hook execution remain
unverified. Existing graph availability in an unrelated session is not proof
of portable plugin execution. The README contains the limited no-worker smoke
checklist. No live worker or writer-service certification is claimed.

The prompt probes enabled writer recommendations only inside disposable child
environments. Installed settings and defaults were not changed.

Before calling a host supported, require all of the following:

1. Install and discover the correct package in the actual trusted host/profile;
   verify writer tools and absence of duplicate hooks/servers.
2. Verify runtime/PATH, authorized workspace and correct authenticated worker
   backend from that GUI-launched process.
3. Generate one grounded Markdown candidate; confirm no source writes occur.
4. Review exact staged bytes, reject once without publication, then approve a
   valid revision and confirm byte-identical no-clobber application.
5. Reject tampered/expired/replayed approvals, changed repository/base state,
   unsafe paths, concurrent target creation and publication ambiguity.
6. Exercise auth failure, tool timeout, cancellation, process restart, incomplete
   usage and parent fallback without duplicate paid calls or partial writes.
7. Benchmark accepted equal-quality direct and delegated documents with all
   phases/failures counted, counterbalanced ordering/cache conditions, and
   representative repeated cases for each host.

## Implementation sequence

1. Implement and test the shared artifact store, lifecycle, parent authorization
   and safe one-new-file publisher over existing generation/validation.
2. Add the local MCP facade, capability/auth preflight, subprocess isolation and
   complete phase ledger; preserve legacy CLI behavior.
3. Extend the existing portable VS Code MCP packaging with the writer server,
   retaining path-safe hooks, and add the separate Desktop extension/Claude Code
   writer declarations.
4. Execute the per-host acceptance matrix above. Keep the feature experimental
   until actual GUI operation, approval behavior and quality/cost gates pass.

No hosted routing service, new VS Code marketplace extension, cloud execution,
automatic install, or default enablement is required by this design.

## Official references

- [VS Code agent plugins](https://code.visualstudio.com/docs/agent-customization/agent-plugins)
- [VS Code plugin authoring reference](https://code.visualstudio.com/docs/agents/reference/agent-plugin-reference)
- [VS Code hooks and harness distinctions](https://code.visualstudio.com/docs/agent-customization/hooks)
- [Copilot hook events and payloads](https://docs.github.com/en/copilot/reference/hooks-reference)
- [Portable MCP configuration](https://agent-plugins.org/plugin-authors/mcp-servers)
- [Claude platform support matrix](https://claude.com/docs/plugins/platform-support.md)
- [Claude Desktop local MCP extensions](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
- [Claude Desktop Code runtime](https://code.claude.com/docs/en/desktop.md)
