/**
 * Product copy. Facts here are taken from the plugin README — keep them in sync
 * when behaviour changes (thresholds, hosts, routes, defaults).
 */
import type { IconName } from "../lib/icons";

export interface Feature {
  id: string;
  icon: IconName;
  title: string;
  summary: string;
  points: string[];
  terminal?: { title: string; lines: { kind: "prompt" | "out" | "ok" | "dim"; text: string }[] };
}

export const PROBLEM_POINTS = [
  {
    title: "Full-file reads flood the parent context",
    body: "Agents open whole files to answer a narrow question. Thousands of source tokens land in your most expensive model's context window, and most of them are never used."
  },
  {
    title: "Premium models do commodity work",
    body: "Summarising a module, scanning references or stamping out boilerplate does not need frontier reasoning — yet it is billed at frontier rates."
  },
  {
    title: "Context pressure degrades judgment",
    body: "As the window fills, the model you rely on for debugging and architecture has less room to think. Quality and cost both suffer."
  }
] as const;

export const HOW_IT_WORKS = [
  {
    step: "01",
    title: "Hook observes the request",
    body: "Pre-tool and prompt hooks see Copilot's view and Claude Code's Read events before the host acts. No extra process is started at this point."
  },
  {
    step: "02",
    title: "Deterministic policy decides",
    body: "Risk, operation, file size, estimated context use, references and independent task count select a route from configured, reviewable thresholds."
  },
  {
    step: "03",
    title: "Bulk goes to the right worker",
    body: "Large reads go to a native quick-reader or the bulk-reader worker; structural questions become knowledge-graph actions; independent tasks become parallel agents."
  },
  {
    step: "04",
    title: "The parent keeps the judgment",
    body: "Debugging, precise edits, security-sensitive and ambiguous work stay with your parent model, which also reviews, applies and verifies every result."
  }
] as const;

export const FEATURES: Feature[] = [
  {
    id: "read-guidance",
    icon: "file",
    title: "Native full-file read guidance",
    summary:
      "When a full-file read is large enough to matter, Auto Router estimates the parent-context tokens it would avoid and recommends the host-native quick-reader instead.",
    points: [
      "Conservative 7,000 estimated source-token threshold — small files and targeted line ranges stay with the host",
      "Only a positive savings estimate triggers a recommendation, after reserving room for the summary",
      "Never starts a worker subprocess from the hook; errors and unknown estimates allow the original read"
    ],
    terminal: {
      title: "pre-tool hook",
      lines: [
        { kind: "dim", text: "# agent requests: view src/billing/ledger_service.py" },
        { kind: "out", text: "estimated source tokens   12,480" },
        { kind: "out", text: "reserved summary budget      256" },
        { kind: "ok", text: "→ recommend native quick-reader (net saving > 0)" },
        { kind: "dim", text: "# targeted line ranges remain available for exact details" }
      ]
    }
  },
  {
    id: "profile-guidance",
    icon: "users",
    title: "Automatic native profile guidance",
    summary:
      "Prompt hooks recommend a right-sized native subagent for clear, low-risk delegated work — without calling a classifier model or replacing native delegation.",
    points: [
      "quick-reader for focused reads, standard-worker for bounded implementation, deep-investigator for substantial analysis",
      "High-risk, security-sensitive, debugging and ambiguous prompts receive no recommendation",
      "Explicit model choices stay authoritative; your global settings are never changed"
    ]
  },
  {
    id: "routing-engine",
    icon: "route",
    title: "Deterministic routing engine",
    summary:
      "Every decision comes from policy you can read in capabilities.yaml — thresholds, timeouts, risk ceilings and result schemas. No black box, no surprise routes.",
    points: [
      "Five routes: bulk-reader, bulk-writer, knowledge-graph, parallel-agents and primary-model-fallback",
      "Each call emits one versioned JSON result: worker, host_action or fallback",
      "Unmatched, ambiguous or high-risk work always falls back to the parent model"
    ],
    terminal: {
      title: "router/cli.py route",
      lines: [
        { kind: "prompt", text: "python router/cli.py route --operation search --risk low" },
        { kind: "out", text: '{ "kind": "host_action",' },
        { kind: "out", text: '  "route": "knowledge-graph",' },
        { kind: "out", text: '  "fallback": "primary-model-fallback" }' }
      ]
    }
  },
  {
    id: "bulk-reader",
    icon: "search",
    title: "Bulk-reader for large, multi-file questions",
    summary:
      "Delegated reads are chunked line-aware under the prompt limit, summarised in parallel and merged in a reduce pass — with schema validation on every result.",
    points: [
      "Configurable 350-line, 3-file or 7,000-token size gates with a 1,000-token minimum",
      "Bounded concurrency (four workers by default, capped at eight) avoids serial CLI start-up latency",
      "Each chunk carries the question, file path and line range so summaries stay grounded"
    ]
  },
  {
    id: "bulk-writer",
    icon: "code",
    title: "Staged bulk-writer and 1-step apply",
    summary:
      "Reference-grounded generation stages validated candidates outside your repository so your parent model previews unified diffs and applies them in one step without re-emitting file bodies.",
    points: [
      "Off-checkout staging store with revisioned artifacts and auto-router preview / apply --approve CLI",
      "Zero-dependency stdio auto-router-writer MCP server wired alongside code-review-graph",
      "No-clobber O_CREAT | O_EXCL publication, base-hash checks for --allow-existing, and batch rollback"
    ]
  },
  {
    id: "graph-parallel",
    icon: "graph",
    title: "Knowledge graph and parallel agents",
    summary:
      "Structural questions — callers, dependencies, impact, architecture — become graph actions kept fresh automatically via background sync and auto-router doctor.",
    points: [
      "Bundled code-review-graph MCP server with non-blocking incremental refresh on git changes",
      "auto-router doctor --fix checks host auth, hook wiring, graph currency and model pricing",
      "Every graph action carries a typed fallback, so a missing tool never stalls the task"
    ]
  },
  {
    id: "cache",
    icon: "database",
    title: "Content-hash result cache",
    summary:
      "Validated worker results are cached by schema version, request metadata, repository identity and file content hashes, so repeat questions cost nothing.",
    points: [
      "Raw source inputs and prompts are not persisted in the output cache",
      "Sensitive paths and binary inputs bypass delegation and caching entirely",
      "TTL, size limit, bypass and disable switches via AUTO_ROUTER_CACHE_* settings"
    ]
  },
  {
    id: "dashboard",
    icon: "chart",
    title: "Savings dashboard and redacted telemetry",
    summary:
      "auto-router --gains opens a static, browser-only dashboard of estimated savings built from your local metrics, telemetry and model pricing.",
    points: [
      "Copilot credits convert at $0.01 USD per credit; figures are labelled as estimates",
      "Telemetry excludes source, prompts, worker responses, credentials and secrets",
      "No server, no frontend packages, nothing uploaded — the snapshot stays on your device"
    ],
    terminal: {
      title: "terminal",
      lines: [
        { kind: "prompt", text: "auto-router --gains" },
        { kind: "ok", text: "✓ loaded metrics.jsonl and telemetry.jsonl" },
        { kind: "ok", text: "✓ priced with config/model_pricing.yaml" },
        { kind: "out", text: "opening ~/.auto-router/dashboard/index.html" }
      ]
    }
  }
];

export const USPS = [
  {
    icon: "scale",
    title: "Deterministic, not a guess",
    body: "Routing is policy, not a classifier call. The same request takes the same route, and every threshold is in a file you can review."
  },
  {
    icon: "shield",
    title: "Fails safe by design",
    body: "Unknown estimate, missing tool or router error? The original action proceeds or the parent model takes over. Your workflow never blocks on Auto Router."
  },
  {
    icon: "cpu",
    title: "Your parent model keeps the judgment",
    body: "Debugging, precise edits, sensitive work and final verification never leave the model you chose. Auto Router only offloads the bulk."
  },
  {
    icon: "lock",
    title: "No new vendor, no API key",
    body: "Workers run through the Copilot or Claude Code CLI you already authenticate. There is no Auto Router API key, endpoint or account."
  },
  {
    icon: "chart",
    title: "Honest, measured savings",
    body: "Estimates are labelled as estimates, assumed baselines are flagged, and writer savings are evidence-gated. No invented numbers."
  },
  {
    icon: "layers",
    title: "Two hosts, one policy",
    body: "The same routing engine serves GitHub Copilot CLI and Claude Code CLI, with matching worker backends selected automatically per host."
  }
] as const;

export const COMPARISON = [
  { label: "Large full-file reads", without: "Loaded into the parent context", with: "Summarised by a native quick-reader when net savings are positive" },
  { label: "Multi-file questions", without: "Read file by file at parent rates", with: "Chunked, summarised in parallel, merged and schema-validated" },
  { label: "Repetitive boilerplate", without: "Generated by the premium model", with: "Staged off-checkout, diff-previewed and applied in 1 step" },
  { label: "Callers and impact analysis", without: "Many exploratory reads", with: "Knowledge-graph action with a typed fallback" },
  { label: "Repeat questions", without: "Paid for every time", with: "Served from a content-hash cache" },
  { label: "Visibility", without: "No idea what was spent where", with: "Local savings dashboard with per-route estimates" }
] as const;

export const HOSTS = [
  { name: "GitHub Copilot CLI", status: "Released", tone: "success", detail: "Requires authenticated copilot, Python 3.10+ and PyYAML" },
  { name: "Claude Code CLI", status: "Released", tone: "success", detail: "Requires authenticated claude, Python 3.10+ and PyYAML" },
  { name: "VS Code Copilot", status: "Experimental", tone: "warning", detail: "Portable MCP and hook paths provided; GUI execution not yet validated" },
  { name: "Claude Desktop (local Code)", status: "Experimental", tone: "warning", detail: "Can load hooks and agents; GUI end-to-end operation not certified" }
] as const;
