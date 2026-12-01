#!/usr/bin/env node
/**
 * Builds the public savings-report snapshot from an `auto-router --gains` dashboard.
 *
 * The generated dashboard embeds raw local metrics and telemetry. Before anything is
 * published this script:
 *   1. drops events whose operation is "test" (and every event sharing their request_id),
 *   2. pre-merges metrics + telemetry exactly as dashboard.js does, so request IDs are
 *      no longer needed,
 *   3. keeps only the fields dashboard.js reads (no request_id, cache_key, schemas),
 *   4. proves the sanitized snapshot yields the same dashboard model as the source.
 *
 * It also vendors router/static/dashboard.js unchanged so the site renders the report
 * with the product's own code.
 *
 * Usage: node scripts/sync-savings-report.mjs [path/to/index.html]
 *        (or set AUTO_ROUTER_DASHBOARD; defaults to ~/.auto-router/dashboard/index.html)
 */
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";

const require = createRequire(import.meta.url);
const WEBSITE_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const DASHBOARD_SOURCE = resolve(WEBSITE_DIR, "..", "router", "static", "dashboard.js");
export const DASHBOARD_VENDORED = join(WEBSITE_DIR, "public", "assets", "report", "dashboard.js");
const DATA_DIR = join(WEBSITE_DIR, "src", "data", "savings");
const USD_PER_CREDIT = 0.01;

/** Every event field dashboard.js reads, except request_id (only needed for merging). */
export const DASHBOARD_FIELDS = Object.freeze([
  "timestamp", "event_type", "operation", "profile", "route", "model",
  "parent_model", "primary_model", "primary_model_name",
  "cache_hit", "cache_result", "cache_state",
  "estimated_source_tokens", "source_tokens",
  "worker_input_tokens", "worker_output_tokens",
  "returned_summary_tokens", "summary_tokens", "primary_output_tokens",
  "estimated_primary_tokens_saved",
  "worker_cache_read_tokens", "cache_read_tokens",
  "worker_cache_write_tokens", "cache_write_tokens",
  "parent_cache_read_tokens", "parent_cache_write_tokens",
  "direct_input_tokens", "direct_output_tokens",
  "parent_review_input_tokens", "parent_application_output_tokens",
  "comparison_basis"
]);

const EXCLUDED_OPERATIONS = new Set(["test"]);

export function loadDashboardApi(source = DASHBOARD_SOURCE) {
  return require(source);
}

export function extractBootstrap(html) {
  const match = String(html).match(
    /<script id="dashboard-bootstrap" type="application\/json">([\s\S]*?)<\/script>/
  );
  if (!match || !match[1].trim()) {
    throw new Error("No dashboard-bootstrap data found. Run `auto-router --gains` first.");
  }
  return JSON.parse(match[1]);
}

function project(event) {
  const kept = {};
  for (const field of DASHBOARD_FIELDS) {
    if (Object.prototype.hasOwnProperty.call(event, field)) kept[field] = event[field];
  }
  return kept;
}

function comparableModel(model) {
  const { data_quality: quality, warnings, ...rest } = model;
  const { input_lines: _inputLines, malformed_lines: _malformed, ...stableQuality } = quality;
  return {
    ...rest,
    data_quality: stableQuality,
    warnings: warnings.filter(warning => !warning.includes("could not be parsed"))
  };
}

export function sanitizeBootstrap(bootstrap, api, { generatedAt = new Date().toISOString() } = {}) {
  const metrics = bootstrap.metricsText == null ? null : api.parseJsonLines(bootstrap.metricsText);
  const telemetry = bootstrap.telemetryText == null ? null : api.parseJsonLines(bootstrap.telemetryText);
  if (!metrics) throw new Error("The dashboard contains no metrics history.");
  if (typeof bootstrap.pricingText !== "string") throw new Error("The dashboard contains no pricing.");

  // Test events are excluded together with every event correlated by request_id, across both files.
  const allEvents = [...metrics.events, ...(telemetry ? telemetry.events : [])];
  const excludedIds = new Set(
    allEvents.filter(event => EXCLUDED_OPERATIONS.has(event.operation) && event.request_id)
      .map(event => String(event.request_id))
  );
  const keep = event => !EXCLUDED_OPERATIONS.has(event.operation) &&
    !(event.request_id && excludedIds.has(String(event.request_id)));
  const metricsEvents = metrics.events.filter(keep);
  const telemetryEvents = telemetry ? telemetry.events.filter(keep) : null;
  const excludedCount = allEvents.length - metricsEvents.length -
    (telemetryEvents ? telemetryEvents.length : 0);
  const merged = telemetryEvents ? api.mergeEvents(metricsEvents, telemetryEvents) : metricsEvents;
  const malformed = metrics.malformedLines + (telemetry ? telemetry.malformedLines : 0);

  const loadWarnings = malformed
    ? [`${malformed} unparseable source line(s) were dropped when this snapshot was taken.`]
    : [];
  const sanitized = {
    metricsText: merged.map(event => JSON.stringify(project(event))).join("\n"),
    telemetryText: null,
    pricingText: bootstrap.pricingText,
    sourceNames: [`Sanitized Auto Router snapshot (${generatedAt.slice(0, 10)})`],
    loadWarnings
  };

  const expected = api.buildDashboardModel({
    metricsText: metricsEvents.map(event => JSON.stringify(event)).join("\n"),
    telemetryText: telemetryEvents ? telemetryEvents.map(event => JSON.stringify(event)).join("\n") : null,
    pricingText: bootstrap.pricingText
  });
  const actual = api.buildDashboardModel(sanitized);
  if (!isDeepStrictEqual(comparableModel(expected), comparableModel(actual))) {
    throw new Error("Sanitized snapshot does not reproduce the source dashboard model.");
  }
  return { bootstrap: sanitized, model: actual, excludedCount, malformed };
}

export function headlineStats(model, events, generatedAt) {
  const timestamps = events.map(event => event.timestamp)
    .filter(value => typeof value === "string" && Number.isFinite(Date.parse(value)))
    .sort();
  const primaryTokensAvoided = events.reduce((sum, event) => {
    const value = Number(event.estimated_primary_tokens_saved);
    return Number.isFinite(value) && value > 0 ? sum + value : sum;
  }, 0);
  const { credits } = model;
  return {
    generatedAt,
    periodStart: timestamps[0] || null,
    periodEnd: timestamps[timestamps.length - 1] || null,
    eventCount: model.event_count,
    pricedRecords: credits.records,
    cacheHits: model.cache_hit_count,
    directCredits: credits.direct_credits,
    routedCredits: credits.routed_credits,
    creditsSaved: credits.credits_saved,
    usdSaved: credits.credits_saved === null ? null : credits.credits_saved * USD_PER_CREDIT,
    savingsPercent: credits.savings_percent,
    primaryTokensAvoided,
    usdPerCredit: USD_PER_CREDIT,
    trend: model.trend.map(row => ({ month: row.month, creditsSaved: row.credits_saved }))
  };
}

export function vendorDashboardScript(source = DASHBOARD_SOURCE, target = DASHBOARD_VENDORED) {
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, readFileSync(source));
}

function main() {
  const input = process.argv[2] || process.env.AUTO_ROUTER_DASHBOARD ||
    join(homedir(), ".auto-router", "dashboard", "index.html");
  const api = loadDashboardApi();
  const generatedAt = new Date().toISOString();
  const { bootstrap, model, excludedCount, malformed } =
    sanitizeBootstrap(extractBootstrap(readFileSync(input, "utf8")), api, { generatedAt });
  const events = api.parseJsonLines(bootstrap.metricsText).events;
  const stats = headlineStats(model, events, generatedAt);

  mkdirSync(DATA_DIR, { recursive: true });
  writeFileSync(join(DATA_DIR, "bootstrap.json"), `${JSON.stringify(bootstrap)}\n`);
  writeFileSync(join(DATA_DIR, "stats.json"), `${JSON.stringify(stats, null, 2)}\n`);
  vendorDashboardScript();

  console.log(`Snapshot written: ${stats.eventCount} events, ${excludedCount} test event(s) excluded, ` +
    `${malformed} malformed line(s) dropped, ${Buffer.byteLength(bootstrap.metricsText)} bytes.`);
  console.log(`Estimated credits saved: ${stats.creditsSaved} (${stats.savingsPercent?.toFixed(2)}%).`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    main();
  } catch (error) {
    console.error(`sync-savings-report failed: ${error.message}`);
    process.exitCode = 1;
  }
}
