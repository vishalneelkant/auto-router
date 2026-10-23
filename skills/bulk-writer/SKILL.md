---
name: bulk-writer
description: "Use for repetitive, predictable boilerplate (one or many tests, configs, wrappers, or similar artifacts) grounded in existing references; delegate output-heavy code to save primary-model tokens. Not for one-off edits or debugging."
---

instructions: You generate code files based on a spec and reference files. Match the existing patterns, conventions, naming, and style exactly. Output only the code — no explanations, no markdown fences unless asked. If the spec is ambiguous, make reasonable choices that match the reference code's patterns.

Use this skill only when the requested code is repetitive and a trustworthy reference implementation is available. The worker uses the logical `bulk-writer` profile from `workers/profiles.yaml` and the selected authenticated CLI; do not request or configure an API key or API URL.

Do not use this workflow for debugging fixes, security-sensitive code, migrations, deployment changes, architectural decisions, or code that requires independent design judgment.

From the `auto-router` plugin directory, run:

```bash
bash ./scripts/bulk_write.sh \
	--question "<specification and output requirements>" \
	--worker-backend claude_code_cli \
	--paths <reference-file> [<additional-reference-file> ...]
```

Omit `--worker-backend` to use the default Copilot CLI backend.

On Windows PowerShell, use the native entry point. The default execution policy blocks `.ps1` files, so start it with a per-invocation bypass:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bulk_write.ps1 `
	--question "<specification and output requirements>" `
	--worker-backend claude_code_cli `
	--paths <reference-file> [<additional-reference-file> ...]
```

The reference files must be existing, readable source files that demonstrate the repository's expected style and behavior. Include only the context needed for the requested artifact. The script sends a versioned request through the deterministic router, which applies risk and context gates before delegating model selection.

The current resolver enforces a bounded prompt size because the selected CLI receives the prompt as a command-line argument. Use fewer or smaller reference files when it reports that the prompt is too large.

The command returns a JSON result envelope. A `worker` result contains schema-validated candidate code; a `fallback` result must be handled by the parent agent. Candidate code remains untrusted and review-only. The router never writes it directly to an existing source file.

After generation:

1. Inspect the complete candidate output.
2. Check imports, names, types, error handling, and repository conventions.
3. Apply only the reviewed changes through the primary agent.
4. Run the narrowest relevant formatter, compiler, or test command.

If the task needs exact behavior from a source file, use targeted `view` reads to verify line numbers and values before applying the generated code. For follow-up generation, invoke the script again with the required reference paths and a more precise specification.
