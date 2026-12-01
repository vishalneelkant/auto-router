// Minimal stand-in for the Amazon SES v2 SendEmail API, used only by the end-to-end suite.
//
//   POST   /v2/email/outbound-emails  store the request, answer like SES
//   GET    /__emails                  list stored requests
//   DELETE /__emails                  forget stored requests
//   GET    /__health                  readiness probe
//
// A request whose body contains FAIL_MARKER gets a 500, so tests can exercise the
// delivery-failure path without shared on/off state between parallel workers.
import { createServer } from "node:http";
import { randomUUID } from "node:crypto";

const PORT = Number(process.env.PORT ?? 4566);
const FAIL_MARKER = "SES-FAIL";
const MAX_STORED = 500;
const emails = [];

function json(response, status, payload) {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(payload));
}

function readBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    request.on("data", chunk => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    request.on("error", reject);
  });
}

const server = createServer(async (request, response) => {
  const { pathname } = new URL(request.url ?? "/", "http://mock");

  if (pathname === "/__health") return json(response, 200, { ok: true });

  if (pathname === "/__emails") {
    if (request.method === "DELETE") {
      emails.length = 0;
      return json(response, 200, { ok: true });
    }
    return json(response, 200, emails);
  }

  if (pathname === "/v2/email/outbound-emails" && request.method === "POST") {
    const raw = await readBody(request);
    if (raw.includes(FAIL_MARKER)) {
      return json(response, 500, { message: "Simulated SES failure" });
    }
    let body;
    try {
      body = JSON.parse(raw);
    } catch {
      return json(response, 400, { message: "Invalid JSON" });
    }
    const messageId = randomUUID();
    emails.push({ messageId, receivedAt: new Date().toISOString(), signed: Boolean(request.headers.authorization), body });
    if (emails.length > MAX_STORED) emails.shift();
    return json(response, 200, { MessageId: messageId });
  }

  return json(response, 404, { message: "Not found" });
});

server.listen(PORT, () => console.log(`mock-ses listening on ${PORT}`));
for (const signal of ["SIGTERM", "SIGINT"]) process.on(signal, () => server.close(() => process.exit(0)));
