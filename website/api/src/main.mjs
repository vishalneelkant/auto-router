import { createServer } from "node:http";
import { createSesMailer } from "./mailer.mjs";
import { createRateLimiter } from "./rate-limit.mjs";
import { createHandler } from "./server.mjs";

function required(name) {
  const value = process.env[name]?.trim();
  if (!value) {
    console.error(JSON.stringify({ level: "fatal", msg: "missing_env", name }));
    process.exit(1);
  }
  return value;
}

function log(entry) {
  console.log(JSON.stringify({ ts: new Date().toISOString(), level: "info", ...entry }));
}

const port = Number(process.env.PORT ?? 3000);
const send = createSesMailer({
  region: required("AWS_REGION"),
  to: required("CONTACT_TO"),
  from: required("CONTACT_FROM"),
  configurationSet: process.env.SES_CONFIGURATION_SET?.trim() || undefined
});

const handler = createHandler({
  send,
  rateLimiter: createRateLimiter({
    limit: Number(process.env.RATE_LIMIT_MAX ?? 5),
    windowMs: Number(process.env.RATE_LIMIT_WINDOW_SECONDS ?? 600) * 1000
  }),
  allowedOrigins: (process.env.ALLOWED_ORIGINS ?? "").split(",").map(origin => origin.trim()).filter(Boolean),
  trustProxy: process.env.TRUST_PROXY === "true",
  log
});

const server = createServer(handler);
server.requestTimeout = 10_000;
server.headersTimeout = 5_000;
server.keepAliveTimeout = 5_000;

server.listen(port, () => log({ msg: "listening", port }));

for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, () => {
    log({ msg: "shutdown", signal });
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 5_000).unref();
  });
}
