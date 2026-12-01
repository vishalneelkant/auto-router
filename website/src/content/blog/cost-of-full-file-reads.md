---
title: "The hidden cost of full-file reads in AI coding agents"
description: "Agents often read whole files to answer narrow questions. We look at why that is expensive and how parent-context savings are estimated before delegating."
pubDate: 2026-11-26
category: "Industry"
readingMinutes: 4
---

Ask a coding agent a narrow question — *where is this retry configured?* — and it will often open an entire file. For a large service module that can be ten thousand tokens or more, all of it landing in the context window of the most capable (and most expensive) model in your session.

## Why it matters

1. **Cost.** Parent-model tokens are priced at frontier rates, even when the work is a simple scan.
2. **Context pressure.** Every token spent on raw source is a token unavailable for reasoning about the actual problem.
3. **Compounding.** Long sessions repeat the pattern across dozens of files.

## Estimating before delegating

Auto Router's pre-tool hook does not delegate every read. For a qualifying full-file read it estimates the **parent-context tokens avoided** — the file's estimated source tokens minus a reserved 256-token summary and the recommendation text. Only a positive estimate leads to a recommendation to use the host-native quick-reader.

Small files and targeted line ranges are left alone, and the automatic hook uses a conservative 7,000 estimated source-token threshold, so line count alone never triggers routing.

## What it does not claim

Native agent usage is not observable by the hook, so the estimate is not a guarantee of end-to-end savings. That is why the [savings dashboard](/savings-report) labels every figure as an estimate and flags assumed baselines.

## Getting started

Install the plugin for [Copilot CLI or Claude Code](/#get-started), work normally, and review `auto-router --gains` after a week.
