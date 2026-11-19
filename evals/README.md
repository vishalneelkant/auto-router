# Auto Router Evaluations

The eval suite validates the plugin's observable behavior without invoking live
Copilot worker models or consuming quota.

Run it from the repository root:

```powershell
python .\evals\run_evals.py
```

The suite covers:

- `view` hook behavior for line-count-only files and the 7,000-token native-reader
  recommendation threshold, without starting a worker CLI subprocess.
- Targeted-read, non-view, and nested-worker bypass behavior.
- Deterministic capability selection for `bulk-reader`, `bulk-writer`,
  `knowledge-graph`, and primary-model fallback.
- Knowledge-graph host actions retain graph operations and include a typed
  primary-model fallback when the parent lacks `code-review-graph`.
- Golden summary facts and references from a deterministic fake worker.
- Worker result schema behavior through `RouterDispatcher`.
- Native profile selection and host-specific model/effort mappings for Claude
  and Copilot.
- Opt-out behavior, explicit model overrides, and conservative fallback for
  high-risk, debugging, and ambiguous prompts.
- Cache miss followed by cache hit.
- Approximate primary-context reduction from source to summary.
- A deterministic credit-savings matrix using the production
  `router_gain.py` calculation and rates from `config/model_pricing.yaml`.
- Task-aware profile cost scenarios that include the prompt-hint token overhead
  at the primary model's input rate and assert positive estimated net token
  savings for priced routes.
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

The profile-selection cost matrix compares priced routes with the fixed
`claude-opus-4.8` primary-model baseline. The Copilot `gpt-6-luna` standard
profile is now included using its configured rates in `config/model_pricing.yaml`.
These scenarios are synthetic and do not predict whether native delegation
will be beneficial for every prompt.

This suite measures routing and implementation behavior. It does not prove
that a live Copilot model is available or that a model produces high-quality
answers for arbitrary repositories. Live worker smoke tests should be run
separately after `copilot login` with an explicitly selected model.
