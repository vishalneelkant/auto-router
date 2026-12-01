---
title: "Seven weeks of real routing: 85% estimated credit savings"
description: "How the Auto Router team's own Copilot CLI usage — 750 routed events over seven weeks — saved an estimated 820 credits against direct parent-model cost."
customer: "Auto Router team (internal usage)"
industry: "Developer tooling"
placeholder: false
order: 1
metrics:
  - value: "85.5%"
    label: "Estimated cost reduction"
  - value: "820.7"
    label: "Credits saved (≈ $8.21)"
  - value: "1.5M"
    label: "Parent-model tokens avoided"
---

## Context

The Auto Router maintainers use the plugin daily on their own repositories with GitHub Copilot CLI. Between **1 October and 19 November 2026** the local metrics and telemetry history recorded 750 routed events after excluding all test traffic.

## What was routed

Nearly all recorded events were reads — large full-file reads and multi-file questions, the work that normally floods a parent model's context window. Deterministic policy sent them to the native quick-reader or the bulk-reader worker; a handful fell back to the parent model, and debugging, precise edits and anything security-sensitive stayed there by design.

## Results

| Measure | Estimate |
| --- | --- |
| Direct parent-model cost | 960.13 credits |
| Routed cost | 139.42 credits |
| Estimated saving | **820.71 credits (85.5%)** |
| Parent-model tokens avoided | 1,502,033 |
| Cache hits | 50 |

Monthly savings grew from 370.8 credits in October to 449.9 credits in November as more of the team's everyday reads qualified for routing.

## Caveats

These are **estimates** produced by the same formulas as the `auto-router --gains` dashboard, priced with the bundled model pricing at $0.01 USD per Copilot credit. They are not billing statements, and they reflect one team's workload. The full, interactive snapshot is published on the [savings report](/savings-report) so you can inspect every figure.

## Try it on your own data

Install the plugin, work normally for a week, then run `auto-router --gains`. You can also load your own `metrics.jsonl` into the [savings report](/savings-report) — files are processed locally in your browser and never uploaded.
