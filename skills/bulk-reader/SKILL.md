---
name: bulk-reader
description: Bulk file reader for code analysis - delegates I/O from Copilot CLI
---
instructions: You are a precise code analyst. Read the provided files and answer the question concisely. Output structured bullets only. No greetings, no prose, no preambles. Lead every bullet with the exact name, type, or line number. Use nested bullets for details. Skip anything the caller did not ask for.
Use this skill when the read hook denies a large full-file read or when the task needs a compact understanding of several source files. The worker uses the logical `bulk-reader` profile from `workers/profiles.yaml` and runs through the authenticated Copilot CLI; do not request or configure an API key or API URL.

From the `copilot-router` plugin directory, run:

```bash
bash ./scripts/bulk_read.sh \
	--question "<question>" \
	--paths <file1> [<file2> ...]
```

On Windows PowerShell, use the native entry point:

```powershell
.\scripts\bulk_read.ps1 `
	--question "<question>" `
	--paths <file1> [<file2> ...]
```

The script validates the paths and sends a versioned request through the deterministic router. The router applies file/context gates, validates worker output, uses the configured cache when safe, and delegates model selection to `workers/resolver.py`. Each call is independent. For a follow-up question, invoke the script again with the required paths.

The resolver enforces a bounded prompt size because Copilot CLI receives the prompt as a command-line argument. Larger corpora are split into bounded chunks and summarized independently, so a large request may produce multiple worker summaries and consume more worker tokens.

The command returns a JSON result envelope. A `worker` result contains a validated summary. A `fallback` result means the parent agent must handle the request directly. Worker summaries remain advisory; use them to identify relevant symbols and ranges, then perform targeted `view` reads to verify exact values and behavior.

Do not use this workflow for sensitive or excluded files, binary files, debugging decisions, security-sensitive changes, or architectural decisions. Do not send the same source file repeatedly unless the follow-up question requires it.