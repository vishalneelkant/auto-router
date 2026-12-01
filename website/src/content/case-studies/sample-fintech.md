---
title: "A fintech platform team keeps review quality and cuts context load"
description: "Illustrative sample: how a payments engineering team could use deterministic routing to keep large service reads out of the parent model's context."
customer: "Sample: payments platform team"
industry: "Financial services"
placeholder: true
order: 2
metrics:
  - value: "—"
    label: "Replace with measured savings"
  - value: "—"
    label: "Replace with tokens avoided"
---

> **Sample case study.** This page is an illustrative placeholder, not a real customer story. Replace it with an approved, attributable case study before launch.

## Challenge

A payments platform team works across large, mature service modules. Agents answering narrow questions were reading entire files, filling the parent model's context window and leaving less room for the careful review this domain demands.

## Approach

- Installed Auto Router for GitHub Copilot CLI on every developer workstation.
- Kept the default 7,000 estimated source-token threshold for native read guidance.
- Left bulk-writer recommendations disabled; boilerplate was generated only on explicit request and always reviewed by the parent model.
- Enabled the bundled code-review-graph server for caller and impact questions.

## Outcome to measure

Use `auto-router --gains` to capture direct versus routed estimated cost, cache hits and parent-model tokens avoided over a representative period, and report them here.
