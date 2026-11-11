from __future__ import annotations

import json
import sys
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

from .gain import DEFAULT_PRICING_FILE, build_report_from_files


REFRESH_INTERVAL_SECONDS = 10 * 60
REFRESH_INTERVAL_MS = REFRESH_INTERVAL_SECONDS * 1000

_DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Auto Router Savings</title>
  <style>
    :root { color-scheme: light; font-family: system-ui, sans-serif; color: #172033; background: #f3f6fb; }
    body { margin: 0; }
    main { max-width: 1080px; margin: 0 auto; padding: 32px 20px 48px; }
    header { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin-bottom: 24px; }
    h1 { margin: 0 0 8px; font-size: clamp(1.7rem, 4vw, 2.4rem); }
    h2 { margin: 0 0 18px; font-size: 1.15rem; }
    p { line-height: 1.5; }
    .muted, .meta { color: #596579; }
    .meta { font-size: .88rem; }
    button { border: 0; border-radius: 8px; padding: 10px 14px; background: #2459c4; color: white; font: inherit; cursor: pointer; }
    button:disabled { opacity: .6; cursor: wait; }
    .grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 16px; }
    .card, .panel { background: white; border: 1px solid #dfe5ef; border-radius: 12px; box-shadow: 0 2px 8px #15233a0a; }
    .card { padding: 18px; }
    .card-label { color: #596579; font-size: .9rem; }
    .card-value { margin-top: 8px; font-size: clamp(1.2rem, 3vw, 1.8rem); font-weight: 700; overflow-wrap: anywhere; }
    .panel { margin-top: 16px; padding: 20px; }
    .bar-row { display: grid; grid-template-columns: 140px minmax(80px, 1fr) 100px; align-items: center; gap: 12px; margin: 14px 0; }
    .bar-track { height: 18px; overflow: hidden; border-radius: 9px; background: #edf1f7; }
    .bar { height: 100%; border-radius: inherit; background: #527ee0; }
    .bar.routed { background: #26a37a; }
    .chart-scroll { overflow-x: auto; }
    #trend { display: block; min-width: 760px; height: 220px; }
    .warning-panel { border-color: #efc979; background: #fff9e9; }
    .warning-panel ul { margin-bottom: 0; padding-left: 22px; }
    .warning-panel li { margin: 6px 0; }
    .notice { margin-top: 20px; padding: 12px 14px; border-left: 4px solid #527ee0; background: #edf3ff; }
    code { overflow-wrap: anywhere; }
    @media (max-width: 780px) {
      .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .bar-row { grid-template-columns: 105px minmax(60px, 1fr) 82px; gap: 8px; font-size: .9rem; }
      header { align-items: center; }
    }
    @media (max-width: 460px) {
      main { padding: 22px 12px 36px; }
      .grid { gap: 8px; }
      .card, .panel { padding: 14px; }
      header { align-items: flex-start; flex-direction: column; }
    }
  </style>
</head>
<body data-refresh-ms="600000">
  <main>
    <header>
      <div>
        <h1>Auto Router savings</h1>
        <p class="muted">Estimated savings from all recorded history.</p>
        <div id="refresh-status" class="meta" role="status">Loading savings data...</div>
      </div>
      <button id="refresh-button" type="button">Refresh now</button>
    </header>

    <section class="grid" aria-label="Savings summary">
      <article class="card"><div class="card-label">Estimated savings</div><div id="savings" class="card-value">N/A</div></article>
      <article class="card"><div class="card-label">Estimated savings rate</div><div id="savings-rate" class="card-value">N/A</div></article>
      <article class="card"><div class="card-label">Recorded events</div><div id="event-count" class="card-value">N/A</div></article>
      <article class="card"><div class="card-label">Cache hits</div><div id="cache-hits" class="card-value">N/A</div></article>
    </section>

    <section class="panel">
      <h2>Estimated direct cost vs. routed cost</h2>
      <div id="cost-comparison" aria-live="polite"></div>
    </section>

    <section class="panel">
      <h2>Estimated savings by month</h2>
      <p class="meta">Monthly values use event timestamps. Events without timestamps remain included in the totals above.</p>
      <div class="chart-scroll"><svg id="trend" role="img" aria-label="Estimated savings by month"></svg></div>
    </section>

    <section id="warnings-panel" class="panel warning-panel" hidden>
      <h2>Data quality and availability</h2>
      <ul id="warnings"></ul>
    </section>

    <p class="notice"><strong>Estimate only:</strong> USD values use 1 credit = $1 and the configured model rates. They are estimates, not verified or invoiced billing.</p>
    <p class="meta">Metrics source: <code id="metrics-file"></code></p>
  </main>
  <script>
    const money = value => value == null || !Number.isFinite(Number(value))
      ? "N/A"
      : "$" + Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 4 });

    function renderComparison(credits) {
      const target = document.getElementById("cost-comparison");
      target.replaceChildren();
      const rows = [
        ["Direct estimate", credits.direct_credits, "direct"],
        ["Routed estimate", credits.routed_credits, "routed"]
      ];
      const max = Math.max(1, ...rows.map(row => Number(row[1]) || 0));
      for (const [label, value, kind] of rows) {
        const row = document.createElement("div");
        row.className = "bar-row";
        const title = document.createElement("span");
        title.textContent = label;
        const track = document.createElement("div");
        track.className = "bar-track";
        const bar = document.createElement("div");
        bar.className = "bar " + kind;
        bar.style.width = value == null ? "0%" : Math.max(0, Number(value) / max * 100) + "%";
        track.append(bar);
        const amount = document.createElement("strong");
        amount.textContent = money(value);
        row.append(title, track, amount);
        target.append(row);
      }
    }

    function renderTrend(rows) {
      const svg = document.getElementById("trend");
      svg.replaceChildren();
      if (!rows.length) {
        const empty = document.createElementNS("http://www.w3.org/2000/svg", "text");
        empty.setAttribute("x", "12");
        empty.setAttribute("y", "35");
        empty.textContent = "No timestamped savings history to chart yet.";
        svg.setAttribute("viewBox", "0 0 760 220");
        svg.append(empty);
        return;
      }
      const values = rows
        .filter(row => row.credits_saved != null)
        .map(row => Number(row.credits_saved))
        .filter(Number.isFinite);
      const max = Math.max(1, ...values.map(Math.abs));
      const width = Math.max(760, rows.length * 56);
      const baseline = 132;
      const height = 88;
      svg.setAttribute("viewBox", `0 0 ${width} 220`);
      svg.setAttribute("width", `${width}px`);
      const axis = document.createElementNS("http://www.w3.org/2000/svg", "line");
      axis.setAttribute("x1", "0");
      axis.setAttribute("x2", String(width));
      axis.setAttribute("y1", String(baseline));
      axis.setAttribute("y2", String(baseline));
      axis.setAttribute("stroke", "#a9b4c5");
      svg.append(axis);
      rows.forEach((row, index) => {
        const value = row.credits_saved == null ? Number.NaN : Number(row.credits_saved);
        const x = index * 56 + 12;
        if (Number.isFinite(value)) {
          const barHeight = Math.max(1, Math.abs(value) / max * height);
          const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
          bar.setAttribute("x", String(x));
          bar.setAttribute("y", String(value >= 0 ? baseline - barHeight : baseline));
          bar.setAttribute("width", "32");
          bar.setAttribute("height", String(barHeight));
          bar.setAttribute("rx", "4");
          bar.setAttribute("fill", value >= 0 ? "#26a37a" : "#df6c68");
          const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
          title.textContent = `${row.period_start}: ${money(value)}`;
          bar.append(title);
          svg.append(bar);
        }
        const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
        label.setAttribute("x", String(x + 16));
        label.setAttribute("y", "158");
        label.setAttribute("text-anchor", "middle");
        label.setAttribute("font-size", "10");
        label.setAttribute("fill", "#596579");
        label.textContent = row.period_start.slice(0, 7);
        svg.append(label);
      });
    }

    function renderWarnings(warnings) {
      const panel = document.getElementById("warnings-panel");
      const list = document.getElementById("warnings");
      list.replaceChildren();
      for (const warning of warnings) {
        const item = document.createElement("li");
        item.textContent = warning;
        list.append(item);
      }
      panel.hidden = warnings.length === 0;
    }

    async function refreshDashboard() {
      const button = document.getElementById("refresh-button");
      const status = document.getElementById("refresh-status");
      button.disabled = true;
      status.textContent = "Refreshing...";
      try {
        const response = await fetch("/api/report", { cache: "no-store" });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
        document.getElementById("savings").textContent = money(data.credits.credits_saved);
        document.getElementById("savings-rate").textContent = data.credits.savings_percent == null
          ? "N/A"
          : Number(data.credits.savings_percent).toFixed(2) + "%";
        document.getElementById("event-count").textContent = Number(data.event_count).toLocaleString();
        document.getElementById("cache-hits").textContent = Number(data.operations.cache_hit_count).toLocaleString();
        document.getElementById("metrics-file").textContent = data.source_file;
        renderComparison(data.credits);
        renderTrend(data.trend);
        renderWarnings(data.warnings);
        status.textContent = `Last refreshed ${new Date(data.updated_at).toLocaleString()}. Automatic refresh every 10 minutes.`;
      } catch (error) {
        status.textContent = `Refresh failed: ${error.message}`;
      } finally {
        button.disabled = false;
      }
    }

    document.getElementById("refresh-button").addEventListener("click", refreshDashboard);
    refreshDashboard();
    window.setInterval(refreshDashboard, Number(document.body.dataset.refreshMs));
  </script>
</body>
</html>
"""


def dashboard_payload(
    *,
    metrics_file: Path | None = None,
    telemetry_file: Path | None = None,
    pricing_file: Path = DEFAULT_PRICING_FILE,
    parent_model: str | None = None,
) -> dict[str, Any]:
    report, warnings = build_report_from_files(
        metrics_file=metrics_file,
        telemetry_file=telemetry_file,
        pricing_file=pricing_file,
        parent_model=parent_model,
        group_by="month",
    )
    credits = report["credits"]
    data_quality = report["data_quality"]
    if report["event_count"] == 0:
        warnings.append("No metrics recorded yet. Run Auto Router to begin collecting history.")
    if credits["records_missing_model_pricing"]:
        models = ", ".join(credits["unpriced_models"]) or "unknown models"
        warnings.append(
            f"{credits['records_missing_model_pricing']} record(s) were excluded because "
            f"model pricing is missing for: {models}."
        )
    if credits["records_missing_generation_comparison"]:
        warnings.append(
            f"{credits['records_missing_generation_comparison']} writer record(s) have no "
            "matched generation comparison, so their savings are unavailable."
        )
    if data_quality["events_missing_complete_token_data"]:
        warnings.append(
            f"{data_quality['events_missing_complete_token_data']} event(s) are missing "
            "complete token data and are excluded from token accounting."
        )
    if data_quality["malformed_lines"]:
        warnings.append(
            f"{data_quality['malformed_lines']} non-empty metrics line(s) could not be parsed."
        )

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "refresh_interval_seconds": REFRESH_INTERVAL_SECONDS,
        "source_file": report["source_file"],
        "event_count": report["event_count"],
        "credits": credits,
        "operations": report["operations"],
        "cache": report["cache"],
        "data_quality": data_quality,
        "pricing": report["pricing"],
        "trend": [
            {"period_start": bucket["period_start"], **bucket["credits"]}
            for bucket in report.get("trend", [])
        ],
        "warnings": warnings,
        "currency": "USD",
        "usd_per_credit": 1,
        "estimation_note": (
            "Estimated savings based on configured model rates; not verified or invoiced billing."
        ),
    }


class _LoopbackDashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _DashboardRequestHandler(BaseHTTPRequestHandler):
    server: _LoopbackDashboardServer

    def do_GET(self) -> None:
        expected_host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != expected_host:
            self.send_error(403, "Use the dashboard's loopback address.")
            return

        request_path = urlsplit(self.path).path
        if request_path == "/":
            self._send_bytes(200, "text/html; charset=utf-8", _DASHBOARD_HTML.encode("utf-8"))
            return
        if request_path != "/api/report":
            self.send_error(404)
            return

        try:
            payload = json.dumps(dashboard_payload(), separators=(",", ":")).encode("utf-8")
        except Exception as exc:
            self.log_error("Dashboard refresh failed: %s", exc)
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})
            return
        self._send_bytes(200, "application/json; charset=utf-8", payload)

    def _send_json(self, status: int, payload: dict[str, str]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body)

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def create_dashboard_server(port: int = 0) -> _LoopbackDashboardServer:
    return _LoopbackDashboardServer(("127.0.0.1", port), _DashboardRequestHandler)


def run_dashboard() -> int:
    with create_dashboard_server() as server:
        address = f"http://127.0.0.1:{server.server_port}/"
        print(f"Auto Router savings dashboard: {address}")
        print("Serving on loopback only. Press Ctrl+C or close this terminal to stop.")
        try:
            opened = webbrowser.open(address, new=2)
        except (webbrowser.Error, OSError) as exc:
            print(f"Could not open a browser automatically: {exc}", file=sys.stderr)
        else:
            if not opened:
                print(f"Open this URL in your browser: {address}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nDashboard stopped.")
    return 0


__all__ = [
    "REFRESH_INTERVAL_SECONDS",
    "create_dashboard_server",
    "dashboard_payload",
    "run_dashboard",
]
