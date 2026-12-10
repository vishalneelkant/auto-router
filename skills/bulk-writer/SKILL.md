---
name: bulk-writer
description: Generate repetitive boilerplate, tests, configs, or wrappers matching existing references. Returns candidate code only; the parent reviews, applies, and tests it. Not for one-off edits, debugging, security-sensitive work, or architectural decisions.
---

Generate predictable code from trustworthy existing reference files. Match their imports, names, types, and conventions. Return the requested JSON candidate contract, not prose or Markdown fences. Unclear requirements return to the parent; do not make independent design decisions.

## Activation and boundaries

Use for repetitive generation or reference-style test generation. Do not use for debugging, precise edits, security-sensitive code, migrations, deployment changes, architectural redesign, or executing tests.

Writer recommendations are opt-in through `AUTO_ROUTER_WRITER_SELECTION_ENABLED=true`. They are disabled by default until controlled Copilot and Claude trials demonstrate acceptable quality and verified positive savings including parent review/application costs. Explicit invocation remains available without the flag.

This skill intentionally uses the existing authenticated host CLI worker, not a native agent profile. A recommendation is advisory: the parent must establish reference availability, safe targets, scope, and risk before invoking it. Respect explicit model preferences; do not substitute a different model to force delegation.

## Invocation

Keep the target repository as the working directory. Resolve the plugin root from this skill's host-provided base directory (two parents above `skills/bulk-writer`); do not assume the plugin is installed inside the target repository or change into the plugin directory.

Windows PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "<plugin-root>\scripts\bulk_write.ps1" `
    --cwd "<target-repository>" `
    --question "Generate repetitive wrappers matching the reference style. Specify each requested artifact's behavior here." `
    --paths "src\Reference.py" `
    --targets "src\First.py" "src\Second.py"
```

Bash:

```bash
bash "<plugin-root>/scripts/bulk_write.sh" \
    --cwd "<target-repository>" \
    --question "Generate repetitive wrappers matching the reference style. Specify each requested artifact's behavior here." \
    --paths "src/Reference.py" \
    --targets "src/First.py" "src/Second.py"
```

For Claude, append `--worker-backend claude_code_cli`; Copilot is the default backend. Use the existing host authentication, not an API key or API URL. If the recommendation supplied `--request-id`, forward it unchanged to correlate recommendation and execution. Supply `--parent-model` only when the parent model is known; it records comparison metadata, not a worker-model override.

`--paths` contains existing readable reference files, resolved relative to `--cwd`. `--targets` contains repository-relative output file paths, which need not exist. Current input limits are at most three reference files, 200 lines, and approximately 4,000 tokens. Independent output limits are configured in `config/capabilities.yaml`: at most three artifacts and a 16,000-character JSON response by default.

## Candidate contract and fallback

With `--targets`, the validated result contains `payload.worker_output`:

```json
{
  "schema_version": 1,
  "kind": "candidate_batch",
  "artifacts": [
    {"target": "src/First.py", "content": "...", "language": "python"},
    {"target": "src/Second.py", "content": "...", "language": "python"}
  ]
}
```

Every requested target must appear exactly once. Invalid, partial, duplicate, excluded, escaping, or oversized batches are rejected together. Targets are checked lexically and after filesystem resolution. Without `--targets`, the legacy single `candidate_code` contract remains available.

A worker result is candidate-only: schema validation does not prove correctness. A fallback or command failure returns control to the parent with its reason; do not silently treat it as successful generation. Authentication/model failures, missing references, uncertain requirements, or oversized generation prompts must not trigger unsafe delegation, automatic file edits, or reader-style chunk concatenation.

After generation, the parent inspects every artifact, checks conventions and behavior, applies only reviewed changes, then runs the narrowest relevant compiler, formatter, and tests. The worker does not apply the batch.

## Staged apply flow (`--stage` & Writer MCP)

To avoid copying full generated bodies through parent output tokens, pass `--stage` (with `bulk_write.{sh,ps1}` or `auto-router execute`) or use the local `auto-router-writer` MCP tools (`writer_prepare` -> `writer_generate` -> `artifact_preview` -> `artifact_approve` -> `artifact_apply`). Staged candidates are stored outside the workspace:

```bash
auto-router preview <artifact_id>
auto-router apply <artifact_id> --approve
```

By default `apply` enforces no-clobber creation (`O_CREAT | O_EXCL`) and re-checks target preconditions; pass `--allow-existing` at staging/preparation time only when intentionally replacing verified base files.

Router-gain distinguishes recommendations, attempts, fallbacks, validated generation, and cache reuse. Writer savings are unavailable without a matched direct-generation baseline and explicit parent review/application token evidence; reader context-reduction estimates are not writer savings.
