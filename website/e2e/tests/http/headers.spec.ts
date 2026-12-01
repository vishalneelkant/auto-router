import { expect, test } from "@playwright/test";
import { gunzipSync } from "node:zlib";
import { withContactSlot } from "../helpers";
import { HTTPS_PORT, probeTls, rawHttp, rawHttps, type RawResponse } from "./raw";

const EXPECTED_SECURITY_HEADERS: Record<string, string | RegExp> = {
  "strict-transport-security": "max-age=63072000; includeSubDomains",
  "content-security-policy": /^default-src 'self'; script-src 'self'; style-src 'self'; .*frame-ancestors 'none'; .*object-src 'none'; .*upgrade-insecure-requests$/,
  "x-content-type-options": "nosniff",
  "x-frame-options": "DENY",
  "referrer-policy": "strict-origin-when-cross-origin",
  "permissions-policy": /camera=\(\), microphone=\(\), geolocation=\(\)/,
  "cross-origin-opener-policy": "same-origin",
  "cross-origin-resource-policy": "same-origin"
};

function expectSecurityHeaders(response: RawResponse, label: string): void {
  for (const [name, expected] of Object.entries(EXPECTED_SECURITY_HEADERS)) {
    const value = String(response.headers[name] ?? "");
    if (typeof expected === "string") expect(value, `${name} on ${label}`).toBe(expected);
    else expect(value, `${name} on ${label}`).toMatch(expected);
  }
  expect(response.headers.server, `server header on ${label}`).toBe("nginx");
  expect(response.headers["x-powered-by"], `x-powered-by on ${label}`).toBeUndefined();
}

async function firstAsset(extension: "css" | "js"): Promise<string> {
  const html = (await rawHttps("/")).body.toString("utf8");
  const pattern = extension === "css" ? /href="(\/_astro\/[^"]+\.css)"/ : /src="(\/_astro\/[^"]+\.js)"/;
  const match = pattern.exec(html);
  expect(match, `an /_astro/ ${extension} asset is referenced from /`).not.toBeNull();
  return match![1];
}

test.describe("Security headers and caching", () => {
  test("HTML pages carry every security header and are revalidated", async () => {
    for (const path of ["/", "/contact", "/blog/deterministic-routing"]) {
      const response = await rawHttps(path);
      expect(response.status).toBe(200);
      expect(response.headers["content-type"]).toMatch(/^text\/html/);
      expect(response.headers["cache-control"]).toBe("no-cache");
      expectSecurityHeaders(response, path);
    }
  });

  test("fingerprinted assets are cached for a year", async () => {
    const css = await firstAsset("css");
    const response = await rawHttps(css);
    expect(response.status).toBe(200);
    expect(response.headers["content-type"]).toMatch(/^text\/css/);
    expect(response.headers["cache-control"]).toBe("public, max-age=31536000, immutable");
    expectSecurityHeaders(response, css);
  });

  test("public files are cached for an hour with the right types", async () => {
    const files: Array<[string, RegExp]> = [
      ["/assets/report/dashboard.js", /javascript/],
      ["/favicon.svg", /^image\/svg\+xml/],
      ["/robots.txt", /^text\/plain/],
      ["/rss.xml", /xml/],
      ["/sitemap-index.xml", /xml/],
      ["/site.webmanifest", /^application\/manifest\+json/]
    ];
    for (const [path, type] of files) {
      const response = await rawHttps(path);
      expect(response.status, path).toBe(200);
      expect(response.headers["content-type"], path).toMatch(type);
      expect(response.headers["cache-control"], path).toBe("public, max-age=3600");
      expectSecurityHeaders(response, path);
    }
  });

  test("missing pages and assets return 404 with headers", async () => {
    const page = await rawHttps("/no-such-page");
    expect(page.status).toBe(404);
    expect(page.body.toString()).toContain("<h1");
    expectSecurityHeaders(page, "404 page");
    expect((await rawHttps("/_astro/missing.css")).status).toBe(404);
    expect((await rawHttps("/missing.png")).status).toBe(404);
  });

  test("text responses are gzip-compressed", async () => {
    const html = await rawHttps("/", { headers: { "Accept-Encoding": "gzip" } });
    expect(html.headers["content-encoding"]).toBe("gzip");
    expect(gunzipSync(html.body).toString("utf8")).toContain("<!DOCTYPE html>");
    const css = await rawHttps(await firstAsset("css"), { headers: { "Accept-Encoding": "gzip" } });
    expect(css.headers["content-encoding"]).toBe("gzip");
    const plain = await rawHttps("/");
    expect(plain.headers["content-encoding"]).toBeUndefined();
  });

  test("hidden files, server internals and directory listings are not exposed", async () => {
    for (const path of ["/.git/config", "/.env", "/nginx.conf", "/_astro/", "/assets/", "/server.mjs"]) {
      let response = await rawHttps(path);
      if (response.status === 301) {
        // Trailing-slash paths are first normalised to /path, which must then be missing.
        expect(response.headers.location, path).toBe(path.replace(/\/+$/, ""));
        response = await rawHttps(response.headers.location!);
      }
      expect([403, 404], path).toContain(response.status);
      expect(response.body.toString(), path).not.toMatch(/Index of|\[core\]|AWS_|server_name/);
    }
  });

  test("the response does not reveal the nginx version", async () => {
    const response = await rawHttps("/no-such-page");
    expect(response.headers.server).toBe("nginx");
    expect(response.body.toString()).not.toMatch(/nginx\/\d/);
  });
});

test.describe("Transport", () => {
  test("HTTP redirects permanently to the HTTPS apex", async () => {
    const response = await rawHttp("/features?x=1");
    expect(response.status).toBe(301);
    expect(response.headers.location).toBe("https://localhost/features?x=1");
    expect(response.headers["strict-transport-security"]).toBeUndefined();
  });

  test("www redirects permanently to the apex over HTTPS", async () => {
    const response = await rawHttps("/blog?ref=www", { host: "www.localhost" });
    expect(response.status).toBe(301);
    expect(response.headers.location).toBe("https://localhost/blog?ref=www");
    expect(response.headers["strict-transport-security"]).toBe(EXPECTED_SECURITY_HEADERS["strict-transport-security"]);
  });

  test("ACME challenges are served over HTTP and the health check is local only", async () => {
    expect((await rawHttp("/.well-known/acme-challenge/missing-token")).status).toBe(404);
    expect((await rawHttp("/nginx-health")).status).toBe(403);
  });

  test("TLS 1.2 and 1.3 are accepted; TLS 1.0 and 1.1 are refused", async () => {
    expect(await probeTls({ minVersion: "TLSv1.3", maxVersion: "TLSv1.3" })).toMatchObject({ ok: true, protocol: "TLSv1.3" });
    expect(await probeTls({ minVersion: "TLSv1.2", maxVersion: "TLSv1.2" })).toMatchObject({ ok: true, protocol: "TLSv1.2" });
    expect((await probeTls({ minVersion: "TLSv1", maxVersion: "TLSv1.1", ciphers: "DEFAULT:@SECLEVEL=0" })).ok).toBe(false);
  });

  // Node's OpenSSL 3 cannot offer RC4/3DES, so probe the weak suites it can still offer:
  // static-RSA key exchange (no forward secrecy) and CBC-mode suites.
  test("weak TLS 1.2 ciphers are refused", async () => {
    for (const cipher of ["AES128-SHA", "AES256-GCM-SHA384", "ECDHE-RSA-AES128-SHA", "ECDHE-RSA-AES256-SHA384"]) {
      const probe = await probeTls({ minVersion: "TLSv1.2", maxVersion: "TLSv1.2", ciphers: `${cipher}:@SECLEVEL=0` });
      expect(probe.ok, cipher).toBe(false);
    }
  });

  test("HTTP/2 is negotiated through ALPN", async () => {
    expect(await probeTls({ alpn: ["h2", "http/1.1"] })).toMatchObject({ ok: true, alpn: "h2" });
  });

  test(`HTTPS listens on ${HTTPS_PORT}`, async () => {
    expect((await rawHttps("/")).status).toBe(200);
  });
});

test.describe("API through nginx", () => {
  test("health is proxied and unknown API paths are 404", async () => {
    const health = await rawHttps("/api/health");
    expect(health.status).toBe(200);
    expect(JSON.parse(health.body.toString())).toMatchObject({ ok: true });
    const unknown = await rawHttps("/api/admin");
    expect(unknown.status).toBe(404);
    expectSecurityHeaders(unknown, "/api/admin");
  });

  test("only POST is allowed on the contact endpoint", async () => {
    const response = await withContactSlot(() => rawHttps("/api/contact"));
    expect(response.status).toBe(403);
    expectSecurityHeaders(response, "GET /api/contact");
  });

  test("oversized bodies are rejected by nginx", async () => {
    const response = await withContactSlot(() =>
      rawHttps("/api/contact", {
        method: "POST",
        headers: { "Content-Type": "application/json", Origin: "https://localhost:8443" },
        body: JSON.stringify({ message: "x".repeat(20_000) })
      })
    );
    expect(response.status).toBe(413);
  });

  test("cross-origin posts are refused", async () => {
    const response = await withContactSlot(() =>
      rawHttps("/api/contact", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", Origin: "https://evil.example" },
        body: "{}"
      })
    );
    expect(response.status).toBe(403);
    expect(response.headers["access-control-allow-origin"]).toBeUndefined();
  });
});
