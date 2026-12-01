import { validateSubmission } from "./validate.mjs";

const MAX_BODY_BYTES = 16 * 1024;
const JSON_TYPE = "application/json";
const FORM_TYPE = "application/x-www-form-urlencoded";

class HttpError extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

function readBody(request, limit = MAX_BODY_BYTES) {
  return new Promise((resolve, reject) => {
    const declared = Number(request.headers["content-length"]);
    if (Number.isFinite(declared) && declared > limit) {
      reject(new HttpError(413, "too_large"));
      request.resume();
      return;
    }
    const chunks = [];
    let size = 0;
    request.on("data", chunk => {
      size += chunk.length;
      if (size > limit) {
        reject(new HttpError(413, "too_large"));
        request.destroy();
        return;
      }
      chunks.push(chunk);
    });
    request.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    request.on("error", reject);
  });
}

function mediaType(header) {
  return (header ?? "").split(";")[0].trim().toLowerCase();
}

function parseBody(contentType, body) {
  if (contentType === JSON_TYPE) {
    try {
      const parsed = JSON.parse(body);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
    } catch {
      // Fall through to the shared error below.
    }
    throw new HttpError(400, "invalid_json");
  }
  if (contentType === FORM_TYPE) {
    return Object.fromEntries(new URLSearchParams(body));
  }
  throw new HttpError(415, "unsupported_media_type");
}

function sendJson(response, status, payload, headers = {}) {
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...headers
  });
  response.end(JSON.stringify(payload));
}

function redirect(response, location) {
  response.writeHead(303, { Location: location, "Cache-Control": "no-store" });
  response.end();
}

/**
 * Creates the request handler for the contact API.
 *
 * @param {object} options
 * @param {(enquiry: object) => Promise<void>} options.send delivers a validated enquiry.
 * @param {{ take(key: string): { allowed: boolean, retryAfterSeconds: number } }} options.rateLimiter
 * @param {string[]} [options.allowedOrigins] browser origins allowed to post; empty allows any.
 * @param {boolean} [options.trustProxy] read the client address from X-Real-IP (set by nginx).
 * @param {(entry: object) => void} [options.log] structured logger; never receives form content.
 * @param {() => number} [options.now]
 */
export function createHandler({ send, rateLimiter, allowedOrigins = [], trustProxy = false, log = () => {}, now = Date.now }) {
  const origins = new Set(allowedOrigins);

  function clientAddress(request) {
    const forwarded = trustProxy ? request.headers["x-real-ip"] : undefined;
    return (typeof forwarded === "string" && forwarded.trim()) || request.socket.remoteAddress || "unknown";
  }

  async function handleContact(request, response) {
    const contentType = mediaType(request.headers["content-type"]);
    const wantsJson = contentType === JSON_TYPE || (request.headers.accept ?? "").includes(JSON_TYPE);
    const reply = (status, code, extra = {}, headers = {}) => {
      if (wantsJson) {
        sendJson(response, status, status < 300 ? { ok: true } : { ok: false, error: code, ...extra }, headers);
      } else {
        redirect(response, status < 300 ? "/contact/thanks" : "/contact/error");
      }
      log({ msg: "contact", status, outcome: code });
    };

    const origin = request.headers.origin;
    if (origin && origins.size > 0 && !origins.has(origin)) {
      reply(403, "forbidden_origin");
      return;
    }

    const limit = rateLimiter.take(clientAddress(request));
    if (!limit.allowed) {
      request.resume();
      reply(429, "rate_limited", {}, { "Retry-After": String(limit.retryAfterSeconds) });
      return;
    }

    let fields;
    try {
      fields = parseBody(contentType, await readBody(request));
    } catch (error) {
      if (error instanceof HttpError) {
        reply(error.status, error.code);
        return;
      }
      throw error;
    }

    const result = validateSubmission(fields, now());
    if (result.spam) {
      // Answer like a success so automated senders learn nothing.
      reply(200, "discarded");
      return;
    }
    if (result.errors) {
      reply(400, "invalid_fields", { fields: result.errors });
      return;
    }

    try {
      await send(result.enquiry);
    } catch (error) {
      log({ msg: "delivery_failed", level: "error", error: error?.name ?? "Error" });
      reply(502, "delivery_failed");
      return;
    }
    reply(200, `sent:${result.enquiry.type}`);
  }

  return async function handler(request, response) {
    const { pathname } = new URL(request.url ?? "/", "http://localhost");
    try {
      if (pathname === "/api/health") {
        if (request.method !== "GET" && request.method !== "HEAD") {
          sendJson(response, 405, { ok: false, error: "method_not_allowed" }, { Allow: "GET, HEAD" });
          return;
        }
        sendJson(response, 200, { ok: true });
        return;
      }
      if (pathname === "/api/contact") {
        if (request.method !== "POST") {
          sendJson(response, 405, { ok: false, error: "method_not_allowed" }, { Allow: "POST" });
          return;
        }
        await handleContact(request, response);
        return;
      }
      sendJson(response, 404, { ok: false, error: "not_found" });
    } catch (error) {
      log({ msg: "unhandled", level: "error", error: error?.name ?? "Error" });
      if (!response.headersSent) sendJson(response, 500, { ok: false, error: "internal" });
      else response.destroy();
    }
  };
}
