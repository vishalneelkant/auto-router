import assert from "node:assert/strict";
import { test } from "node:test";
import { composeEmail, createSesMailer } from "../src/mailer.mjs";
import { createRateLimiter } from "../src/rate-limit.mjs";

const enquiry = {
  type: "sales",
  name: "Grace Hopper",
  email: "grace@example.com",
  company: "",
  teamSize: "",
  message: "Rolling out to 40 engineers."
};

test("composes a plain-text email that replies to the sender", () => {
  const email = composeEmail(enquiry, { to: "team@auto-router.in", from: "no-reply@auto-router.in" });
  assert.equal(email.FromEmailAddress, "no-reply@auto-router.in");
  assert.deepEqual(email.Destination.ToAddresses, ["team@auto-router.in"]);
  assert.deepEqual(email.ReplyToAddresses, ["grace@example.com"]);
  assert.equal(email.Content.Simple.Subject.Data, "[auto-router.in] Team or enterprise rollout from Grace Hopper");
  assert.match(email.Content.Simple.Body.Text.Data, /Company: {3}-\n/);
  assert.match(email.Content.Simple.Body.Text.Data, /Rolling out to 40 engineers\./);
});

test("sends through the SES client with the configuration set", async () => {
  const sent = [];
  const send = createSesMailer({
    to: "team@auto-router.in",
    from: "no-reply@auto-router.in",
    configurationSet: "website",
    client: { send: async command => sent.push(command.input) }
  });
  await send(enquiry);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].ConfigurationSetName, "website");
});

test("rate limiter allows the limit per window, then reports retry time", () => {
  let clock = 0;
  const limiter = createRateLimiter({ limit: 2, windowMs: 10_000, now: () => clock });
  assert.equal(limiter.take("a").allowed, true);
  assert.equal(limiter.take("a").allowed, true);
  clock = 4_000;
  assert.deepEqual(limiter.take("a"), { allowed: false, retryAfterSeconds: 6 });
  assert.equal(limiter.take("b").allowed, true);
  clock = 10_000;
  assert.equal(limiter.take("a").allowed, true);
});

test("rate limiter memory stays bounded", () => {
  const limiter = createRateLimiter({ limit: 1, windowMs: 60_000, now: () => 0, maxKeys: 3 });
  for (const key of ["a", "b", "c", "d", "e"]) limiter.take(key);
  assert.equal(limiter.size, 3);
});
