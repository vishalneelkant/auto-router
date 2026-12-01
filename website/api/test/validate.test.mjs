import assert from "node:assert/strict";
import { test } from "node:test";
import { MIN_FILL_MS, validateSubmission } from "../src/validate.mjs";

const NOW = 1_800_000_000_000;

function submission(overrides = {}) {
  return {
    type: "demo",
    name: "Ada Lovelace",
    email: "Ada@Example.com",
    company: "Analytical Engines",
    teamSize: "11–50",
    message: "We would like a walkthrough for our platform team.",
    consent: "yes",
    website: "",
    startedAt: String(NOW - 60_000),
    ...overrides
  };
}

test("accepts a complete submission and normalises it", () => {
  const { enquiry } = validateSubmission(submission({ name: "  Ada\r\nLovelace ", message: "Line one\r\nline two ok" }), NOW);
  assert.deepEqual(enquiry, {
    type: "demo",
    name: "Ada Lovelace",
    email: "ada@example.com",
    company: "Analytical Engines",
    teamSize: "11–50",
    message: "Line one\nline two ok"
  });
});

test("reports every invalid field", () => {
  const result = validateSubmission(
    { type: "spam", name: "", email: "not-an-email", company: "x".repeat(121), teamSize: "9000", message: "short", consent: "" },
    NOW
  );
  assert.deepEqual(result.errors, ["type", "name", "email", "company", "teamSize", "message", "consent"]);
});

test("rejects over-long messages and treats non-objects as empty", () => {
  assert.deepEqual(validateSubmission(submission({ message: "x".repeat(5001) }), NOW).errors, ["message"]);
  assert.ok(validateSubmission(null, NOW).errors.includes("name"));
});

test("flags honeypot and too-fast submissions as spam", () => {
  assert.deepEqual(validateSubmission(submission({ website: "https://spam.example" }), NOW), { spam: true });
  assert.deepEqual(validateSubmission(submission({ startedAt: String(NOW - MIN_FILL_MS + 1) }), NOW), { spam: true });
});

test("skips the time trap when JavaScript did not set it or the clock is ahead", () => {
  assert.ok(validateSubmission(submission({ startedAt: "" }), NOW).enquiry);
  assert.ok(validateSubmission(submission({ startedAt: String(NOW + 5_000) }), NOW).enquiry);
});
