---
name: bulk-reader
description: "Delegate high-volume source reading to the Copilot Router worker. Use for files over 350 lines, questions across 3 or more files, or large diffs where a compact summary is sufficient."
---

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

The script validates the paths, packages the requested files, and delegates model selection to `workers/resolver.py`. Each call is independent. For a follow-up question, invoke the script again with the required paths.

The resolver enforces a bounded prompt size because Copilot CLI receives the prompt as a command-line argument. Larger corpora are split into bounded chunks and summarized independently, so a large request may produce multiple worker summaries and consume more worker tokens.

The worker response is advisory and may contain incorrect line numbers or conclusions. Use it to identify relevant symbols and ranges, then perform targeted `view` reads to verify exact line numbers, values, and behavior before making edits or reporting a final result.

Do not use this workflow for sensitive or excluded files, binary files, debugging decisions, security-sensitive changes, or architectural decisions. Do not send the same source file repeatedly unless the follow-up question requires it.