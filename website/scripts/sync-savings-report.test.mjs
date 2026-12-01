import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import {
  DASHBOARD_SOURCE,
  DASHBOARD_VENDORED,
  extractBootstrap,
  headlineStats,
  loadDashboardApi,
  sanitizeBootstrap,
  vendorDashboardScript
} from "./sync-savings-report.mjs";

const api = loadDashboardApi();
const PRICING = [
  "baseline_model: big",
  "models:",
  "  big:",
  "    input: 3",
  "    output: 15",
  "    cache_read: 0.3",
  "    cache_write: 3.75",
  "  small:",
  "    input: 0.25",
  "    output: 2",
  "    cache_read: 0.025",
  "    cache_write: 0.3"
].join("\n");

const lines = events => events.map(event => JSON.stringify(event)).join("\n");

function fixture() {
  const metrics = [
    { timestamp: "2026-10-02T10:00:00Z", operation: "read", profile: "bulk-reader", model: "small",
      cache_hit: false, estimated_source_tokens: 4000, worker_input_tokens: 4200,
      worker_output_tokens: 90, returned_summary_tokens: 60, estimated_primary_tokens_saved: 3940 },
    { timestamp: "2026-11-03T10:00:00Z", operation: "test", profile: "bulk-reader", model: "small",
      estimated_source_tokens: 999999, worker_input_tokens: 1, worker_output_tokens: 1,
      returned_summary_tokens: 1 }
  ];
  const telemetry = [
    { event_type: "route_result", timestamp: "2026-10-02T10:00:01Z", request_id: "secret-a",
      cache_key: "hash-a", output_schema: "[redacted]", operation: "read", route: "bulk-reader",
      estimated_source_tokens: 2000, worker_input_tokens: 2100, worker_output_tokens: 40,
      returned_summary_tokens: 30, model: "small" },
    { event_type: "route_attempt", timestamp: "2026-10-02T10:00:00Z", request_id: "secret-a",
      operation: "read", route: "bulk-reader", cache_hit: true },
    { event_type: "route_attempt", timestamp: "2026-11-03T10:00:00Z", request_id: "secret-t",
      operation: "test", route: "parallel-agents" },
    { event_type: "route_result", timestamp: "2026-11-03T10:00:01Z", request_id: "secret-t",
      operation: "write", route: "parallel-agents", estimated_source_tokens: 500000,
      worker_input_tokens: 1, worker_output_tokens: 1, returned_summary_tokens: 1, model: "small" }
  ];
  return { metricsText: lines(metrics), telemetryText: lines(telemetry), pricingText: PRICING };
}

test("extractBootstrap reads the embedded dashboard JSON", () => {
  const html = `<script id="dashboard-bootstrap" type="application/json">{"metricsText":"","telemetryText":null,"pricingText":"x"}</script>`;
  assert.equal(extractBootstrap(html).pricingText, "x");
  assert.throws(() => extractBootstrap("<html></html>"), /auto-router --gains/);
});

test("sanitized snapshot drops identifiers and test events but keeps the dashboard model", () => {
  const { bootstrap, model, excludedCount } = sanitizeBootstrap(fixture(), api,
    { generatedAt: "2026-11-30T00:00:00.000Z" });

  assert.equal(bootstrap.telemetryText, null);
  assert.doesNotMatch(bootstrap.metricsText, /secret-|hash-a|output_schema|request_id|cache_key/);
  assert.doesNotMatch(bootstrap.metricsText, /"operation":"test"/);
  assert.equal(excludedCount, 3, "test events and their correlated telemetry are excluded");
  assert.equal(model.event_count, 2);
  assert.equal(model.cache_hit_count, 1);
  assert.ok(model.credits.credits_saved > 0);
  assert.deepEqual(model.trend.map(row => row.month), ["October"]);
  assert.match(bootstrap.sourceNames[0], /2026-11-30/);
});

test("headlineStats reports period, totals and avoided parent tokens", () => {
  const { bootstrap, model } = sanitizeBootstrap(fixture(), api, { generatedAt: "2026-11-30T00:00:00.000Z" });
  const events = api.parseJsonLines(bootstrap.metricsText).events;
  const stats = headlineStats(model, events, "2026-11-30T00:00:00.000Z");

  assert.equal(stats.eventCount, 2);
  assert.equal(stats.primaryTokensAvoided, 3940);
  assert.equal(stats.periodStart, "2026-10-02T10:00:00Z");
  assert.equal(stats.usdSaved, stats.creditsSaved * 0.01);
});

test("vendored dashboard.js is byte-identical to router/static/dashboard.js", () => {
  assert.deepEqual(readFileSync(DASHBOARD_VENDORED), readFileSync(DASHBOARD_SOURCE),
    "Run `npm run sync:report` to refresh the vendored copy.");

  const dir = mkdtempSync(join(tmpdir(), "ar-vendor-"));
  try {
    const target = join(dir, "nested", "dashboard.js");
    vendorDashboardScript(DASHBOARD_SOURCE, target);
    assert.deepEqual(readFileSync(target), readFileSync(DASHBOARD_SOURCE));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
