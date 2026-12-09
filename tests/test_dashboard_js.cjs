const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {
  buildDashboardModel,
  buildShareCardSvg,
  formatCredits,
  formatShareSnippet,
  mergeEvents,
  parseJsonLines,
  parseDashboardBootstrap,
  parsePricingYaml
} = require("../router/static/dashboard.js");

const pricingYaml = `version: 1
unit: credits_per_million_tokens
baseline_model: direct-model
aliases:
  direct: direct-model
models:
  direct-model:
    input: 500
    output: 2500
    cache_read: 50
    cache_write: 625
  worker-model:
    input: 25
    output: 200
    cache_read: 2.5
    cache_write: 0
`;

function event(overrides = {}) {
  return {
    profile: "bulk-reader",
    operation: "read",
    model: "worker-model",
    estimated_source_tokens: 1000,
    worker_input_tokens: 200,
    worker_output_tokens: 50,
    returned_summary_tokens: 100,
    timestamp: "2024-01-02T00:00:00Z",
    ...overrides
  };
}

function testPricingParserPreservesConfiguredBaselineAndRates() {
  const parsed = parsePricingYaml(pricingYaml);
  assert.equal(parsed.baseline_model, "direct-model");
  assert.equal(parsed.models["direct-model"].input, 500);
  assert.equal(parsed.aliases.direct, "direct-model");

  const configured = parsePricingYaml(fs.readFileSync(
    path.join(__dirname, "..", "config", "model_pricing.yaml"),
    "utf8"
  ));
  assert.equal(configured.baseline_model, "claude-opus-4.8");
  assert.equal(configured.models["claude-opus-4.8"].input, 500);
}

function testJsonlParserCountsMalformedLines() {
  const parsed = parseJsonLines(`\uFEFF${JSON.stringify(event())}\nnot-json\n[]\n`);
  assert.equal(parsed.events.length, 1);
  assert.equal(parsed.nonEmptyLines, 3);
  assert.equal(parsed.malformedLines, 2);
}

function testMetricsAndTelemetryMergeByRequestId() {
  const merged = mergeEvents(
    [{ request_id: "one", worker_input_tokens: 2, profile: "bulk-reader" }],
    [{ request_id: "one", cache_hit: true }, { request_id: "two", success: true }]
  );
  assert.equal(merged.length, 2);
  assert.equal(merged[0].worker_input_tokens, 2);
  assert.equal(merged[0].cache_hit, true);
}

function testDashboardCalculatesCreditTrendAcrossYears() {
  const result = buildDashboardModel({
    metricsText: [
      event({ request_id: "one" }),
      event({ request_id: "two", timestamp: "2024-03-02T00:00:00Z" }),
      event({ request_id: "three", timestamp: "2025-01-02T00:00:00Z" }),
      event({ request_id: "four", timestamp: "2025-03-02T00:00:00Z" })
    ].map(item => JSON.stringify(item)).join("\n"),
    telemetryText: `${JSON.stringify({ request_id: "one", cache_hit: true })}\n`,
    pricingText: pricingYaml
  });

  assert.equal(result.event_count, 4);
  assert.equal(result.cache_hit_count, 1);
  assert.equal(result.credits.records, 4);
  assert.equal(result.credits.direct_credits, 3);
  assert.equal(result.credits.routed_credits, 1.06);
  assert.equal(result.credits.credits_saved, 1.94);
  assert.equal(result.trend.length, 2);
  assert.deepEqual(result.trend.map(row => row.month), ["January", "March"]);
  assert.deepEqual(result.trend.map(row => row.credits_saved), [0.97, 0.97]);
  assert.equal(formatCredits(1), "1 credit");
  assert.equal(formatCredits(result.credits.credits_saved), "1.94 credits");
  assert.equal(formatCredits(null), "N/A");
  assert.deepEqual(result.warnings, []);
}

function fakeElement(tagName) {
  return {
    tagName,
    children: [],
    attributes: {},
    style: {},
    dataset: {},
    parentElement: { clientWidth: 760 },
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener() {},
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name] ?? null; },
    removeAttribute(name) { delete this.attributes[name]; }
  };
}

function testDashboardRendersCreditsAndAccessibleMonthLabels() {
  const elements = new Map();
  const getElement = name => {
    if (!elements.has(name)) elements.set(name, fakeElement(name));
    return elements.get(name);
  };
  getElement("dashboard-bootstrap").textContent = JSON.stringify({
    metricsText: [
      event({ request_id: "jan-2024" }),
      event({ request_id: "jan-2025", timestamp: "2025-01-02T00:00:00Z" })
    ].map(item => JSON.stringify(item)).join("\n"),
    telemetryText: null,
    pricingText: pricingYaml,
    sourceNames: [],
    loadWarnings: []
  });

  const previousWindow = global.window;
  const previousDocument = global.document;
  const dashboardPath = require.resolve("../router/static/dashboard.js");
  const cachedModule = require.cache[dashboardPath];
  global.window = {};
  global.document = {
    getElementById: getElement,
    querySelector: getElement,
    createElement: name => fakeElement(name),
    createElementNS: (_namespace, name) => fakeElement(name)
  };
  delete require.cache[dashboardPath];
  try {
    require(dashboardPath);
  } finally {
    if (previousWindow === undefined) delete global.window;
    else global.window = previousWindow;
    if (previousDocument === undefined) delete global.document;
    else global.document = previousDocument;
    delete require.cache[dashboardPath];
    if (cachedModule) require.cache[dashboardPath] = cachedModule;
  }

  assert.equal(getElement("savings").textContent, "0.97 credits");
  assert.deepEqual(
    getElement("cost-comparison").children.map(row => row.children[2].textContent),
    ["1.5 credits", "0.53 credits"]
  );
  const trend = getElement("trend");
  assert.deepEqual(
    trend.children.filter(child => child.tagName === "text").map(label => label.textContent),
    ["January"]
  );
  const bar = trend.children.find(child => child.tagName === "rect");
  assert.equal(bar.children[0].textContent, "January: 0.97 credits");
  const html = fs.readFileSync(
    path.join(__dirname, "..", "router", "static", "index.html"),
    "utf8"
  );
  assert.match(html, /aria-label="Estimated credits saved by month"/);
  assert.doesNotMatch(html, /Estimated USD savings/);
  assert.match(html, /1 Copilot credit = \$0\.01 USD/);
}

function testDashboardRetainsEvidenceAndMalformedDataWarnings() {
  const writerEvent = event({
    profile: "bulk-writer",
    operation: "generate",
    timestamp: "2024-01-05T00:00:00Z"
  });
  const incompleteEvent = {
    profile: "bulk-reader",
    estimated_source_tokens: 20,
    timestamp: "2024-01-06T00:00:00Z"
  };
  const result = buildDashboardModel({
    metricsText: [
      JSON.stringify(event({ request_id: "reader" })),
      JSON.stringify(writerEvent),
      JSON.stringify(incompleteEvent),
      "broken json"
    ].join("\n"),
    telemetryText: null,
    pricingText: pricingYaml
  });

  assert.equal(result.credits.records_missing_generation_comparison, 1);
  assert.equal(result.data_quality.events_missing_complete_token_data, 1);
  assert.equal(result.data_quality.malformed_lines, 1);
  assert.equal(result.warnings.length, 3);
  assert.ok(result.warnings.some(warning => warning.includes("matched generation comparison")));
  assert.ok(result.warnings.some(warning => warning.includes("complete token data")));
  assert.ok(result.warnings.some(warning => warning.includes("could not be parsed")));
}

function testMissingPricingDoesNotClaimSavingsOrInventModelRates() {
  const result = buildDashboardModel({
    metricsText: `${JSON.stringify(event())}\n`,
    telemetryText: null,
    pricingText: null
  });
  assert.equal(result.credits.credits_saved, null);
  assert.deepEqual(result.credits.unpriced_models, []);
  assert.ok(result.warnings.some(warning => warning.includes("Pricing unavailable")));
}

function testUnpricedModelIsExcludedAndNamedInWarning() {
  const result = buildDashboardModel({
    metricsText: `${JSON.stringify(event({ model: "unconfigured-model" }))}\n`,
    telemetryText: null,
    pricingText: pricingYaml
  });
  assert.equal(result.credits.records, 0);
  assert.equal(result.credits.records_missing_model_pricing, 1);
  assert.ok(result.warnings.some(warning => warning.includes("unconfigured-model")));
}

function testUnsupportedPricingYamlFailsClearly() {
  assert.throws(() => parsePricingYaml(`${pricingYaml}extra:\n  nested: value\n`), /Unsupported YAML structure/);
}

function testDashboardBootstrapLoadsLocalHistory() {
  const metricsText = `${JSON.stringify(event())}\n`;
  const bootstrap = parseDashboardBootstrap(JSON.stringify({
    metricsText,
    telemetryText: null,
    pricingText: pricingYaml,
    sourceNames: ["Metrics: metrics.jsonl", "Pricing: model_pricing.yaml"],
    loadWarnings: []
  }));
  const result = buildDashboardModel(bootstrap);

  assert.equal(result.event_count, 1);
  assert.equal(result.credits.direct_credits, 0.75);
  assert.equal(result.credits.routed_credits, 0.265);
  assert.deepEqual(bootstrap.sourceNames, ["Metrics: metrics.jsonl", "Pricing: model_pricing.yaml"]);
  assert.deepEqual(bootstrap.loadWarnings, []);
  assert.equal(parseDashboardBootstrap(""), null);
}

function testDashboardBootstrapRejectsMalformedData() {
  assert.throws(() => parseDashboardBootstrap("{"), SyntaxError);
  assert.throws(() => parseDashboardBootstrap(JSON.stringify({
    metricsText: 4,
    telemetryText: null,
    pricingText: null
  })), /metricsText/);
  assert.throws(() => parseDashboardBootstrap(JSON.stringify({
    metricsText: null,
    telemetryText: null,
    pricingText: null,
    sourceNames: "metrics.jsonl"
  })), /source names/);
}

function testShareSnippetAndCardSvgFormatSavingsSafely() {
  const result = buildDashboardModel({
    metricsText: `${JSON.stringify(event({ request_id: "one" }))}\n`,
    telemetryText: null,
    pricingText: pricingYaml
  });
  const snippet = formatShareSnippet(result, "https://auto-router.duckdns.org/");
  assert.match(snippet, /Saved ~64\.7% \(0\.485 credits est\.\) across 1 routed events/);
  assert.match(snippet, /https:\/\/auto-router\.duckdns\.org\/savings-report/);

  const svg = buildShareCardSvg(result, "auto-router.duckdns.org");
  assert.match(svg, /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg"/);
  assert.match(svg, /64\.7%/);
  assert.match(svg, /0\.485 credits/);

  const empty = buildDashboardModel({
    metricsText: `${JSON.stringify(event())}\n`,
    telemetryText: null,
    pricingText: null
  });
  assert.equal(formatShareSnippet(empty), "");
}

testPricingParserPreservesConfiguredBaselineAndRates();
testJsonlParserCountsMalformedLines();
testMetricsAndTelemetryMergeByRequestId();
testDashboardCalculatesCreditTrendAcrossYears();
testDashboardRendersCreditsAndAccessibleMonthLabels();
testDashboardRetainsEvidenceAndMalformedDataWarnings();
testMissingPricingDoesNotClaimSavingsOrInventModelRates();
testUnpricedModelIsExcludedAndNamedInWarning();
testUnsupportedPricingYamlFailsClearly();
testDashboardBootstrapLoadsLocalHistory();
testDashboardBootstrapRejectsMalformedData();
testShareSnippetAndCardSvgFormatSavingsSafely();
console.log("Dashboard JavaScript tests passed (12).");
