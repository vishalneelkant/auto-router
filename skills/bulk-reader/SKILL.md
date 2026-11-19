---
name: bulk-reader
description: "Use before reading, summarizing, searching, or reviewing 3+ source files, a full file over 350 lines, or roughly 7,000+ tokens; delegate bulk context to reduce primary-model tokens."
---
instructions: You are a precise code analyst. Read the provided files and answer the question concisely. Output structured bullets only. No greetings, no prose, no preambles. Lead every bullet with the exact name, type, or line number. Use nested bullets for details. Skip anything the caller did not ask for.
Use this skill when a host read hook denies a large full-file read or when the task needs a compact understanding of several source files. For applicable read-only bulk lookup or summarization, have the host delegate to its native `auto-router-quick-reader` agent/profile. In Claude Code, use the corresponding `auto-router:quick-reader` profile when available. Delegate through the host's native agent mechanism; this skill does not invoke that agent through Python or another programmatic API.

The host remains responsible for the task and is the final decision-maker. Treat the quick-reader's findings as advisory: use them to identify relevant symbols and line ranges, then make targeted reads to verify exact values and behavior. For full-file summaries, cite locations as `path:Lstart-Lend`; do not retry a denied full-file read when targeted reads can verify the needed details.

Do not delegate sensitive or excluded files, binary files, debugging decisions, security-sensitive changes, or architectural decisions. Keep those investigations with the host. Do not send the same source file repeatedly unless the follow-up question requires it. Respect the user's model choices; do not override a requested model to force delegation. If the native agent/profile is unavailable or unsuitable, handle the read directly in the host.

Do not launch a CLI subprocess or invoke a `bulk_read` wrapper as part of this skill, including in response to a denied read or when a request spans multiple chunks. CLI routes are for explicit invocation outside this skill only.