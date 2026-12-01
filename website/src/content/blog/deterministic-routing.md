---
title: "Why deterministic routing beats a classifier for coding agents"
description: "A model that decides which model to use adds cost, latency and unpredictability. Here is why Auto Router routes with reviewable policy instead."
pubDate: 2026-11-18
category: "Engineering"
readingMinutes: 5
---

It is tempting to solve model routing with another model: ask a small classifier which worker should handle each request. Auto Router deliberately does not. Its routing is **deterministic policy**, and the classifier boundary in the codebase is disabled.

## The signals are already known

For coding agents, the features that decide whether work can be offloaded are cheap to compute and do not need inference:

- **Operation** — read, search, review or generate.
- **Risk** — debugging, security-sensitive and ambiguous work stays with the parent.
- **File size and estimated context use** — is the read large enough to be worth delegating?
- **References** — does generation have real examples to ground it?
- **Independent task count** — can work run in parallel?

Given those inputs, a threshold table in `config/capabilities.yaml` is easier to reason about than a probability.

## Predictability is a feature

The same request takes the same route every time. When a developer asks *why* a read was delegated, the answer is a number and a threshold — for example, an estimated 12,000 source tokens against a 7,000-token gate — not a model's opinion.

## Failing safe is simpler

Every route has a defined fallback. If an estimate is unknown or non-positive, the original read proceeds. If the knowledge-graph tool is missing, the parent receives a typed `primary-model-fallback` with the original query. Nothing waits on an extra inference call that might time out.

## Where a classifier could help later

A future classifier may *suggest* a route for eligible low-confidence requests, gated by a configured confidence threshold, with failure returning to the parent model. Deterministic policy would remain authoritative.

## The takeaway

Offload the bulk with rules you can read; keep judgment with the model you chose. That is the whole design.
