---
title: "A data infrastructure group standardises routing across two hosts"
description: "Illustrative sample: how a team split between Copilot CLI and Claude Code could apply one reviewable routing policy to both hosts."
customer: "Sample: data infrastructure group"
industry: "Data platforms"
placeholder: true
order: 3
metrics:
  - value: "2"
    label: "Hosts on one policy"
  - value: "—"
    label: "Replace with measured savings"
---

> **Sample case study.** This page is an illustrative placeholder, not a real customer story. Replace it with an approved, attributable case study before launch.

## Challenge

Half of the group used GitHub Copilot CLI and half used Claude Code. Each developer had their own habits for delegating reads, and there was no shared view of what agent work cost.

## Approach

- Installed Auto Router for both hosts; host hook events selected the matching worker backend automatically.
- Reviewed `config/capabilities.yaml` together and agreed on thresholds and risk ceilings.
- Used parallel-agent actions for explicitly independent work items such as per-service documentation updates.

## Outcome to measure

Compare per-host savings from the dashboard and track fallback rates to confirm high-risk work stayed with the parent model.
