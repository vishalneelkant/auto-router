---
name: bulk-writer
description: "Delegate predictable, reference-based boilerplate generation to the Copilot Router worker. Use for repetitive tests, DTOs, type definitions, configuration stubs, and documentation scaffolds that follow an existing repository pattern."
---

Use this skill only when the requested code is repetitive and a trustworthy reference implementation is available. The worker uses the logical `bulk-writer` profile from `workers/profiles.yaml` and runs through the authenticated Copilot CLI; do not request or configure an API key or API URL.

Do not use this workflow for debugging fixes, security-sensitive code, migrations, deployment changes, architectural decisions, or code that requires independent design judgment.

From the `copilot-router` plugin directory, run:

```bash
bash ./scripts/bulk_write.sh \
	--question "<specification and output requirements>" \
	--paths <reference-file> [<additional-reference-file> ...]
```

On Windows PowerShell, use the native entry point:

```powershell
.\scripts\bulk_write.ps1 `
	--question "<specification and output requirements>" `
	--paths <reference-file> [<additional-reference-file> ...]
```

The reference files must be existing, readable source files that demonstrate the repository's expected style and behavior. Include only the context needed for the requested artifact. The script sends a versioned request through the deterministic router, which applies risk and context gates before delegating model selection.

The current resolver enforces a bounded prompt size because Copilot CLI receives the prompt as a command-line argument. Use fewer or smaller reference files when it reports that the prompt is too large.

The command returns a JSON result envelope. A `worker` result contains schema-validated candidate code; a `fallback` result must be handled by the parent agent. Candidate code remains untrusted and review-only. The router never writes it directly to an existing source file.

After generation:

1. Inspect the complete candidate output.
2. Check imports, names, types, error handling, and repository conventions.
3. Apply only the reviewed changes through the primary agent.
4. Run the narrowest relevant formatter, compiler, or test command.

If the task needs exact behavior from a source file, use targeted `view` reads to verify line numbers and values before applying the generated code. For follow-up generation, invoke the script again with the required reference paths and a more precise specification.
