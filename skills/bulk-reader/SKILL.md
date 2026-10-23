---
name: bulk-reader
description: "Use before reading, summarizing, searching, or reviewing 3+ source files, a full file over 350 lines, or roughly 7,000+ tokens; delegate bulk context to reduce primary-model tokens."
---
instructions: You are a precise code analyst. Read the provided files and answer the question concisely. Output structured bullets only. No greetings, no prose, no preambles. Lead every bullet with the exact name, type, or line number. Use nested bullets for details. Skip anything the caller did not ask for.
Use this skill when a host read hook denies a large full-file read or when the task needs a compact understanding of several source files. The worker uses the logical `bulk-reader` profile from `workers/profiles.yaml` and the selected host's authenticated CLI; do not request or configure an API key or API URL.

From the `auto-router` plugin directory, run:

```bash
bash ./scripts/bulk_read.sh \
	--question "<question>" \
	--worker-backend claude_code_cli \
	--paths <file1> [<file2> ...]
```

Omit `--worker-backend` to use the default Copilot CLI backend.

On Windows PowerShell, use the native entry point. The default execution policy blocks `.ps1` files, so start it with a per-invocation bypass:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bulk_read.ps1 `
	--question "<question>" `
	--worker-backend claude_code_cli `
	--paths <file1> [<file2> ...]
```

These `bulk_read` wrappers are path-based: they create a routed request from the supplied paths and question. Keep using them for planned bulk reads; they do not take a raw hook event.

### Handling a denied full-file read

The Copilot `view` and Claude Code `Read` pre-tool hooks only deny the tool call; they do not run a worker. For a denied full-file read, the parent should send the blocked raw JSON event to the router once and include a meaningful question for the user's current task. The router accepts Copilot's `toolName: "view"`/`toolArgs` event and Claude Code's `tool_name: "Read"`/`tool_input.file_path` event, then converts it into a low-risk read/summary request and selects the corresponding worker backend.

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

From the repository root, provide that raw event on standard input:

PowerShell:

```powershell
python .\auto-router\router\cli.py execute --request-file - --question "<the user's current task/question>"
```

Bash:

```bash
python3 ./auto-router/router/cli.py execute --request-file - --question "<the user's current task/question>"
```

Consume the validated result or fallback and continue from it; do not retry the blocked full-file `view`.

The script validates the paths and sends a versioned request through the deterministic router. The router applies file/context gates, validates worker output, uses the configured cache when safe, and delegates model selection to `workers/resolver.py`. Each call is independent. For a follow-up question, invoke the script again with the required paths.

The resolver enforces a bounded prompt size because the selected CLI receives the prompt as a command-line argument. Larger corpora are split into bounded chunks and summarized independently, so a large request may produce multiple worker summaries and consume more worker tokens.

The command returns a JSON result envelope. A `worker` result contains a validated summary. A `fallback` result means the parent agent must handle the request directly. Worker summaries remain advisory; use them to identify relevant symbols and ranges, then perform targeted `view` reads to verify exact values and behavior.

Automatic full-file read summaries include source line numbers. Cite relevant locations as `path:Lstart-Lend`, then use targeted reads only when the exact code is needed.

Do not use this workflow for sensitive or excluded files, binary files, debugging decisions, security-sensitive changes, or architectural decisions. Do not send the same source file repeatedly unless the follow-up question requires it.