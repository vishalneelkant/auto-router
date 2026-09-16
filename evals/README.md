# Copilot Router Evaluations

The eval suite validates the plugin's observable behavior without invoking live
Copilot worker models or consuming quota.

Run it from the repository root:

```powershell
python .\copilot-router\evals\run_evals.py
```

The suite covers:

- `view` hook allow/deny behavior at and around the 350-line threshold.
- Targeted-read, non-view, and nested-worker bypass behavior.
- Deterministic capability selection for `bulk-reader`, `bulk-writer`,
  `knowledge-graph`, and primary-model fallback.
- Knowledge-graph host actions retain graph operations and include a typed
  primary-model fallback when the parent lacks `code-review-graph`.
- Golden summary facts and references from a deterministic fake worker.
- Worker result schema behavior through `RouterDispatcher`.
- Cache miss followed by cache hit.
- Approximate primary-context reduction from source to summary.
- A deterministic credit-savings matrix using the production
  `router_gain.py` calculation and rates from `config/model_pricing.yaml`.
- Worker latency measurement.

Token estimates use the same rough convention as the router metrics:

```text
estimated tokens = characters / 4
```

The credit matrix compares `gpt-5-mini` worker processing with a
`claude-opus-4.8` direct baseline across several read-heavy workloads. Each
case deliberately has higher end-to-end routed token usage than source usage,
then verifies that the lower configured worker rates still produce at least
90% estimated credit savings. The output includes direct credits, routed
credits, saved credits, the savings percentage, and net token change.

This is a deterministic benchmark of the checked-in rates and scenarios. It
does not represent exact Copilot billing or guarantee the same savings for
every workload.

This suite measures routing and implementation behavior. It does not prove
that a live Copilot model is available or that a model produces high-quality
answers for arbitrary repositories. Live worker smoke tests should be run
separately after `copilot login` with an explicitly selected model.
