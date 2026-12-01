import assert from "node:assert/strict";
import { createServer } from "node:http";
import { after, before, beforeEach, test } from "node:test";
import { createRateLimiter } from "../src/rate-limit.mjs";
import { createHandler } from "../src/server.mjs";

const ORIGIN = "https://auto-router.in";
const sent = [];
const logs = [];
let failDelivery = false;
let server;
let baseUrl;

const valid = {
  type: "demo",
  name: "Ada Lovelace",
  email: "ada@example.com",
  message: "Please show us routing on our monorepo.",
  consent: "yes",
  website: "",
  startedAt: ""
};

before(async () => {
  const handler = createHandler({
    send: async enquiry => {
      if (failDelivery) throw Object.assign(new Error("boom"), { name: "MessageRejected" });
      sent.push(enquiry);
    },
    rateLimiter: createRateLimiter({ limit: 3, windowMs: 60_000 }),
    allowedOrigins: [ORIGIN],
    trustProxy: true,
    log: entry => logs.push(entry)
  });
  server = createServer(handler);
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${server.address().port}`;
});

after(() => new Promise(resolve => server.close(resolve)));

beforeEach(() => {
  sent.length = 0;
  logs.length = 0;
  failDelivery = false;
});

let ipCounter = 0;
function post(body, { ip = `203.0.113.${++ipCounter}`, json = true, headers = {} } = {}) {
  return fetch(`${baseUrl}/api/contact`, {
    method: "POST",
    redirect: "manual",
    headers: {
      "Content-Type": json ? "application/json" : "application/x-www-form-urlencoded",
      Origin: ORIGIN,
      "X-Real-IP": ip,
      ...headers
    },
    body: json ? JSON.stringify(body) : new URLSearchParams(body).toString()
  });
}

test("health check", async () => {
  const response = await fetch(`${baseUrl}/api/health`);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { ok: true });
});

test("delivers a valid JSON submission", async () => {
  const response = await post(valid);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  assert.deepEqual(await response.json(), { ok: true });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].email, "ada@example.com");
});

test("redirects no-JS form posts to the thanks and error pages", async () => {
  const ok = await post(valid, { json: false });
  assert.equal(ok.status, 303);
  assert.equal(ok.headers.get("location"), "/contact/thanks");

  const bad = await post({ ...valid, email: "nope" }, { json: false });
  assert.equal(bad.status, 303);
  assert.equal(bad.headers.get("location"), "/contact/error");
});

test("returns the invalid field names", async () => {
  const response = await post({ ...valid, consent: "no", message: "hi" });
  assert.equal(response.status, 400);
  assert.deepEqual(await response.json(), { ok: false, error: "invalid_fields", fields: ["message", "consent"] });
  assert.equal(sent.length, 0);
});

test("silently discards honeypot submissions", async () => {
  const response = await post({ ...valid, website: "spam" });
  assert.equal(response.status, 200);
  assert.equal(sent.length, 0);
});

test("rejects foreign origins, bad JSON, wrong media types and oversized bodies", async () => {
  assert.equal((await post(valid, { headers: { Origin: "https://evil.example" } })).status, 403);
  const badJson = await fetch(`${baseUrl}/api/contact`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Real-IP": "198.51.100.1" },
    body: "{not json"
  });
  assert.equal(badJson.status, 400);
  const text = await fetch(`${baseUrl}/api/contact`, {
    method: "POST",
    headers: { "Content-Type": "text/plain", Accept: "application/json", "X-Real-IP": "198.51.100.2" },
    body: "hello"
  });
  assert.equal(text.status, 415);
  assert.equal((await post({ ...valid, message: "x".repeat(20_000) })).status, 413);
  assert.equal(sent.length, 0);
});

test("rate limits per client address", async () => {
  const ip = "192.0.2.50";
  for (let attempt = 0; attempt < 3; attempt += 1) {
    assert.equal((await post(valid, { ip })).status, 200);
  }
  const limited = await post(valid, { ip });
  assert.equal(limited.status, 429);
  assert.ok(Number(limited.headers.get("retry-after")) > 0);
  assert.equal((await post(valid, { ip: "192.0.2.51" })).status, 200);
});

test("reports delivery failures without logging form content", async () => {
  failDelivery = true;
  const response = await post(valid);
  assert.equal(response.status, 502);
  const logged = JSON.stringify(logs);
  assert.match(logged, /MessageRejected/);
  assert.doesNotMatch(logged, /ada@example\.com|monorepo|Lovelace/);
});

test("rejects other methods and paths", async () => {
  const get = await fetch(`${baseUrl}/api/contact`);
  assert.equal(get.status, 405);
  assert.equal(get.headers.get("allow"), "POST");
  assert.equal((await fetch(`${baseUrl}/api/other`)).status, 404);
});
