import { execFileSync } from "node:child_process";
import { expect, test } from "@playwright/test";
import { API_URL, ORIGIN, SES_FAIL_MARKER, emailsContaining, expectNoEmail, expectOneEmail, uniqueToken } from "../helpers";

// Talks to the API container directly (published on 127.0.0.1 by the e2e overlay), so these
// requests bypass the nginx rate limit. The overlay raises the API's own limit for the suite.

const CONTACT = `${API_URL}/api/contact`;
const JSON_HEADERS = { "Content-Type": "application/json", Origin: ORIGIN };

function validFields(token: string, overrides: Record<string, string> = {}): Record<string, string> {
  return {
    type: "demo",
    name: `Contract ${token}`,
    email: `${token}@example.com`,
    company: "Example Ltd",
    teamSize: "2–10",
    message: `Contract test message ${token}`,
    consent: "yes",
    website: "",
    startedAt: "",
    ...overrides
  };
}

async function postJson(body: unknown, headers: Record<string, string> = JSON_HEADERS) {
  const response = await fetch(CONTACT, { method: "POST", headers, body: typeof body === "string" ? body : JSON.stringify(body) });
  return { response, json: (await response.json().catch(() => null)) as Record<string, unknown> | null };
}

async function postForm(fields: Record<string, string>, headers: Record<string, string> = {}) {
  return fetch(CONTACT, {
    method: "POST",
    redirect: "manual",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Origin: ORIGIN, ...headers },
    body: new URLSearchParams(fields).toString()
  });
}

test.describe("Routing and methods", () => {
  test("health answers GET and HEAD and rejects other methods", async () => {
    const get = await fetch(`${API_URL}/api/health`);
    expect(get.status).toBe(200);
    expect(await get.json()).toEqual({ ok: true });
    expect(get.headers.get("cache-control")).toBe("no-store");
    expect(get.headers.get("x-content-type-options")).toBe("nosniff");

    expect((await fetch(`${API_URL}/api/health`, { method: "HEAD" })).status).toBe(200);

    const post = await fetch(`${API_URL}/api/health`, { method: "POST" });
    expect(post.status).toBe(405);
    expect(post.headers.get("allow")).toBe("GET, HEAD");
  });

  test("contact only accepts POST", async () => {
    for (const method of ["GET", "PUT", "DELETE", "PATCH"]) {
      const response = await fetch(CONTACT, { method });
      expect(response.status, method).toBe(405);
      expect(response.headers.get("allow"), method).toBe("POST");
      expect(await response.json(), method).toEqual({ ok: false, error: "method_not_allowed" });
    }
  });

  test("unknown paths are 404 without leaking internals", async () => {
    for (const path of ["/", "/api", "/api/contact/extra", "/api/../etc/passwd", "/.env"]) {
      const response = await fetch(`${API_URL}${path}`);
      expect(response.status, path).toBe(404);
      expect(await response.json(), path).toEqual({ ok: false, error: "not_found" });
      expect(response.headers.get("x-powered-by"), path).toBeNull();
    }
  });
});

test.describe("Request guards", () => {
  test("a foreign Origin is refused before anything is read", async () => {
    const token = uniqueToken("origin");
    const { response, json } = await postJson(validFields(token), { "Content-Type": "application/json", Origin: "https://evil.example" });
    expect(response.status).toBe(403);
    expect(json).toEqual({ ok: false, error: "forbidden_origin" });
    await expectNoEmail(token);
  });

  test("unsupported media types are 415 for JSON clients and the error page for browsers", async () => {
    for (const type of ["text/plain", "multipart/form-data; boundary=x", "application/xml"]) {
      const { response, json } = await postJson("type=demo", { "Content-Type": type, Accept: "application/json", Origin: ORIGIN });
      expect(response.status, type).toBe(415);
      expect(json, type).toEqual({ ok: false, error: "unsupported_media_type" });

      const browser = await fetch(CONTACT, { method: "POST", redirect: "manual", headers: { "Content-Type": type, Origin: ORIGIN }, body: "type=demo" });
      expect(browser.status, type).toBe(303);
      expect(browser.headers.get("location"), type).toBe("/contact/error");
    }
  });

  test("malformed or non-object JSON is 400 invalid_json", async () => {
    for (const body of ["{not json", "[]", "null", '"text"', "42"]) {
      const { response, json } = await postJson(body);
      expect(response.status, body).toBe(400);
      expect(json, body).toEqual({ ok: false, error: "invalid_json" });
    }
  });

  test("bodies over 16 KB are 413", async () => {
    const token = uniqueToken("large");
    const { response, json } = await postJson(validFields(token, { message: "x".repeat(17 * 1024) }));
    expect(response.status).toBe(413);
    expect(json).toEqual({ ok: false, error: "too_large" });
    await expectNoEmail(token);
  });
});

test.describe("Validation", () => {
  test("an empty submission lists every required field", async () => {
    const { response, json } = await postJson({});
    expect(response.status).toBe(400);
    expect(json).toEqual({ ok: false, error: "invalid_fields", fields: ["type", "name", "email", "message", "consent"] });
  });

  const invalidCases: Array<[string, Record<string, string>, string]> = [
    ["unknown type", { type: "admin" }, "type"],
    ["name too long", { name: "n".repeat(101) }, "name"],
    ["email without domain dot", { email: "someone@localhost" }, "email"],
    ["email with header injection", { email: "victim@example.com\r\nBcc: evil@example.com" }, "email"],
    ["company too long", { company: "c".repeat(121) }, "company"],
    ["unknown team size", { teamSize: "9000" }, "teamSize"],
    ["message too short", { message: "too short" }, "message"],
    ["message too long", { message: "m".repeat(5001) }, "message"],
    ["consent not given", { consent: "no" }, "consent"]
  ];

  for (const [label, overrides, field] of invalidCases) {
    test(`rejects ${label}`, async () => {
      const token = uniqueToken("invalid");
      const { response, json } = await postJson(validFields(token, overrides));
      expect(response.status).toBe(400);
      expect(json).toEqual({ ok: false, error: "invalid_fields", fields: [field] });
      await expectNoEmail(token);
    });
  }

  test("boundary lengths are accepted", async () => {
    const token = uniqueToken("bounds");
    const { response } = await postJson(
      validFields(token, { name: `${token} ${"n".repeat(100 - token.length - 1)}`, company: "c".repeat(120), message: `${token} ${"m".repeat(4000)}` })
    );
    expect(response.status).toBe(200);
    await expectOneEmail(token);
  });
});

test.describe("Delivery", () => {
  test("a valid JSON submission is delivered once with the expected envelope", async () => {
    const token = uniqueToken("deliver");
    const { response, json } = await postJson(validFields(token, { email: `${token}@Example.COM`, type: "sales" }));
    expect(response.status).toBe(200);
    expect(json).toEqual({ ok: true });
    expect(response.headers.get("cache-control")).toBe("no-store");

    const email = await expectOneEmail(token);
    expect(email.signed).toBe(true);
    expect(email.body.FromEmailAddress).toBe("Auto Router <no-reply@auto-router.in>");
    expect(email.body.Destination.ToAddresses).toEqual(["sales@auto-router.in"]);
    expect(email.body.ReplyToAddresses).toEqual([`${token}@example.com`]);
    expect(email.body.Content.Simple.Subject.Data).toBe(`[auto-router.in] Team or enterprise rollout from Contract ${token} (Example Ltd)`);
    expect(email.body.Content.Simple.Body.Text.Data).toContain("Team size: 2–10");
  });

  test("an SES failure is reported as 502 delivery_failed", async () => {
    const { response, json } = await postJson(validFields(uniqueToken("ses"), { message: `Please fail ${SES_FAIL_MARKER} now` }));
    expect(response.status).toBe(502);
    expect(json).toEqual({ ok: false, error: "delivery_failed" });
  });

  test("CR/LF and control characters cannot reach the subject or headers", async () => {
    const token = uniqueToken("inject");
    const { response } = await postJson(
      validFields(token, {
        name: `Eve ${token}\r\nBcc: evil@example.com`,
        company: "Acme\u0000\u0007\nX-Injected: 1",
        message: `Line one ${token}\r\nLine two\rLine three`
      })
    );
    expect(response.status).toBe(200);
    const email = await expectOneEmail(token);
    const subject = email.body.Content.Simple.Subject.Data;
    expect(subject).not.toMatch(/[\r\n\u0000-\u001f]/);
    expect(subject).toBe(`[auto-router.in] Demo request from Eve ${token} Bcc: evil@example.com (Acme X-Injected: 1)`);
    expect(email.body.Destination.ToAddresses).toEqual(["sales@auto-router.in"]);
    expect(email.body.Content.Simple.Body.Text.Data).toContain(`Line one ${token}\nLine two\nLine three`);
    expect(email.body.Content.Simple.Body.Text.Data).not.toContain("\r");
  });

  test("form content never appears in the API logs", async () => {
    const token = uniqueToken("privacy");
    await postJson(validFields(token));
    await expectOneEmail(token);
    await postJson(validFields(`${token}-fail`, { message: `Fail ${SES_FAIL_MARKER} ${token}` }));
    const logs = execFileSync("docker", ["logs", "auto-router-e2e-api-1"], { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
    expect(logs).toContain('"outcome":"sent:demo"');
    expect(logs).not.toContain(token);
  });
});

test.describe("Spam traps", () => {
  test("a filled honeypot looks like success but sends nothing", async () => {
    const token = uniqueToken("honeypot");
    const { response, json } = await postJson(validFields(token, { website: "https://spam.example" }));
    expect(response.status).toBe(200);
    expect(json).toEqual({ ok: true });
    await expectNoEmail(token);
  });

  test("a submission faster than the minimum fill time is discarded", async () => {
    const token = uniqueToken("fast");
    const { response } = await postJson(validFields(token, { startedAt: String(Date.now() - 500) }));
    expect(response.status).toBe(200);
    await expectNoEmail(token);
  });

  test("an old enough timestamp, or none (JavaScript off), is accepted", async () => {
    const slow = uniqueToken("slow");
    expect((await postJson(validFields(slow, { startedAt: String(Date.now() - 10_000) }))).response.status).toBe(200);
    await expectOneEmail(slow);

    const noJs = uniqueToken("nojs");
    expect((await postJson(validFields(noJs, { startedAt: "" }))).response.status).toBe(200);
    await expectOneEmail(noJs);
  });
});

test.describe("No-JavaScript form posts", () => {
  test("a valid urlencoded post redirects to the thanks page", async () => {
    const token = uniqueToken("form-ok");
    const response = await postForm(validFields(token));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/contact/thanks");
    await expectOneEmail(token);
  });

  test("an invalid urlencoded post redirects to the error page", async () => {
    const token = uniqueToken("form-bad");
    const response = await postForm(validFields(token, { consent: "" }));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/contact/error");
    expect(await emailsContaining(token)).toHaveLength(0);
  });

  test("a urlencoded post that asks for JSON gets JSON", async () => {
    const response = await postForm(validFields(uniqueToken("form-json"), { type: "nope" }), { Accept: "application/json" });
    expect(response.status).toBe(400);
    expect(await response.json()).toEqual({ ok: false, error: "invalid_fields", fields: ["type"] });
  });
});
