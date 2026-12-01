export interface FaqItem {
  question: string;
  /** Plain text; rendered as paragraphs and reused verbatim in FAQPage JSON-LD. */
  answer: string;
}

export const FAQ: FaqItem[] = [
  {
    question: "What is Auto Router?",
    answer:
      "Auto Router is a context-aware plugin for GitHub Copilot CLI and Claude Code CLI. It makes deterministic routing decisions so large reads, multi-file summaries and predictable boilerplate are handled by lighter workers, while your parent model keeps debugging, precise edits, review and verification."
  },
  {
    question: "Which hosts are supported?",
    answer:
      "GitHub Copilot CLI and Claude Code CLI are the released targets. VS Code Copilot and Claude Desktop local Code can load the plugin, but GUI end-to-end operation is still experimental and not certified. Remote, cloud, WSL and container environments are unvalidated."
  },
  {
    question: "Do I need an API key or a new account?",
    answer:
      "No. There is no Auto Router API key, endpoint or account. Workers run through the Copilot CLI or Claude Code CLI you already authenticate. You need Python 3.10 or later and PyYAML."
  },
  {
    question: "Does my code go anywhere new?",
    answer:
      "Eligible delegation sends task context and references to the authenticated CLI you selected — the same provider your host already uses. Sensitive paths and binary inputs bypass delegation and caching. Telemetry is redacted and excludes source, prompts, worker responses, credentials and secrets."
  },
  {
    question: "Will it change my model or settings?",
    answer:
      "No. Native profile guidance only recommends a subagent profile; it does not change your auto tier or other global settings, and explicit model choices remain authoritative. You can disable prompt guidance with AUTO_ROUTER_AUTO_SELECTION_ENABLED=false."
  },
  {
    question: "How are savings calculated?",
    answer:
      "Each successful delegation records an estimated event. The dashboard prices direct and routed token estimates with the bundled model pricing and converts Copilot credits at $0.01 USD each. Results are estimates, not billing statements, and an assumed baseline model is labelled as assumed."
  },
  {
    question: "Can Auto Router write code into my repository?",
    answer:
      "No worker writes source files. Bulk-writer returns schema-validated candidates for predictable, reference-based boilerplate; the parent model reviews, applies and validates them. Automatic writer recommendations are opt-in and off by default."
  },
  {
    question: "What happens when something goes wrong?",
    answer:
      "Auto Router fails safe. If an estimate is unknown or non-positive, or the router hits an error, the original read is allowed. Every knowledge-graph action carries a typed fallback, and unmatched or high-risk work goes straight to the parent model."
  },
  {
    question: "Does it use extra quota?",
    answer:
      "Nested workers are additional Copilot CLI or Claude Code CLI processes and may consume additional quota. The savings dashboard shows estimated direct versus routed cost so you can judge the trade-off with your own data."
  },
  {
    question: "How do I roll it out to a team?",
    answer:
      "Each developer installs the plugin from the host's plugin manager in under a minute. For a guided rollout, policy tuning or a walkthrough of the savings dashboard with your data, request a demo."
  }
];
