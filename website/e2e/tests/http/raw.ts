import { request as httpRequest, type IncomingHttpHeaders } from "node:http";
import { request as httpsRequest } from "node:https";
import { connect } from "node:tls";

export interface RawResponse {
  status: number;
  headers: IncomingHttpHeaders;
  body: Buffer;
}

export interface RawOptions {
  method?: string;
  headers?: Record<string, string>;
  body?: string | Buffer;
  /** TLS server name and Host header; defaults to localhost. */
  host?: string;
}

const target = new URL(process.env.E2E_BASE_URL ?? "https://localhost:8443");
export const HTTPS_PORT = Number(target.port || 443);
export const HTTP_PORT = Number(process.env.HTTP_PORT ?? 8080);

/** A raw HTTPS request (no redirects, no decompression) against the local nginx. */
export function rawHttps(path: string, options: RawOptions = {}): Promise<RawResponse> {
  const host = options.host ?? target.hostname;
  return new Promise((resolve, reject) => {
    const req = httpsRequest(
      {
        host: "127.0.0.1",
        port: HTTPS_PORT,
        path,
        method: options.method ?? "GET",
        servername: host,
        rejectUnauthorized: false,
        headers: { Host: `${host}:${HTTPS_PORT}`, ...options.headers }
      },
      res => collect(res, resolve, reject)
    );
    req.on("error", reject);
    req.end(options.body);
  });
}

/** A raw plain-HTTP request against nginx's port 80 listener. */
export function rawHttp(path: string, options: RawOptions = {}): Promise<RawResponse> {
  const host = options.host ?? target.hostname;
  return new Promise((resolve, reject) => {
    const req = httpRequest(
      { host: "127.0.0.1", port: HTTP_PORT, path, method: options.method ?? "GET", headers: { Host: host, ...options.headers } },
      res => collect(res, resolve, reject)
    );
    req.on("error", reject);
    req.end(options.body);
  });
}

function collect(
  res: import("node:http").IncomingMessage,
  resolve: (value: RawResponse) => void,
  reject: (error: Error) => void
): void {
  const chunks: Buffer[] = [];
  res.on("data", chunk => chunks.push(chunk));
  res.on("end", () => resolve({ status: res.statusCode ?? 0, headers: res.headers, body: Buffer.concat(chunks) }));
  res.on("error", reject);
}

export interface TlsProbe {
  ok: boolean;
  protocol?: string | null;
  alpn?: string | false | null;
  error?: string;
}

/** Opens a TLS connection with the given limits and reports what was negotiated. */
export function probeTls(options: { minVersion?: "TLSv1" | "TLSv1.1" | "TLSv1.2" | "TLSv1.3"; maxVersion?: "TLSv1" | "TLSv1.1" | "TLSv1.2" | "TLSv1.3"; alpn?: string[]; ciphers?: string }): Promise<TlsProbe> {
  return new Promise(resolve => {
    const socket = connect({
      host: "127.0.0.1",
      port: HTTPS_PORT,
      servername: target.hostname,
      rejectUnauthorized: false,
      minVersion: options.minVersion,
      maxVersion: options.maxVersion,
      ALPNProtocols: options.alpn,
      ciphers: options.ciphers
    });
    socket.setTimeout(5_000);
    socket.once("secureConnect", () => {
      resolve({ ok: true, protocol: socket.getProtocol(), alpn: socket.alpnProtocol });
      socket.end();
    });
    socket.once("error", error => resolve({ ok: false, error: error.message }));
    socket.once("timeout", () => {
      resolve({ ok: false, error: "timeout" });
      socket.destroy();
    });
  });
}
