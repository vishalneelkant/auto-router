from __future__ import annotations

import json
import shutil
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .compat import default_data_root, env_value
from .gain import DEFAULT_PRICING_FILE, build_report_from_files, metrics_path
from .telemetry import telemetry_path as default_telemetry_path


USD_PER_CREDIT = 0.01
STATIC_DASHBOARD_FILE = Path(__file__).resolve().parent / "static" / "index.html"
_BOOTSTRAP_MARKER = '<script id="dashboard-bootstrap" type="application/json"></script>'


def _dashboard_output_directory() -> Path:
    configured = env_value("AUTO_ROUTER_DATA_DIR")
    root = Path(configured).expanduser() if configured else default_data_root()
    return root / "dashboard"


def _read_dashboard_source(path: Path, label: str, warnings: list[str]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        warnings.append(f"Could not read local {label} file '{path.name}': {exc}")
        return None


def create_dashboard_snapshot(
    *,
    metrics_file: Path | None = None,
    telemetry_file: Path | None = None,
    pricing_file: Path | None = None,
    output_directory: Path | None = None,
) -> Path:
    metrics_file = metrics_file or metrics_path()
    telemetry_file = telemetry_file or default_telemetry_path()
    pricing_file = pricing_file or DEFAULT_PRICING_FILE

    load_warnings: list[str] = []
    metrics_text = _read_dashboard_source(metrics_file, "metrics", load_warnings)
    telemetry_text = _read_dashboard_source(telemetry_file, "telemetry", load_warnings)
    pricing_text = _read_dashboard_source(pricing_file, "pricing", load_warnings)
    source_names = [
        f"{label}: {path.name}"
        for label, path, text in (
            ("Metrics", metrics_file, metrics_text),
            ("Telemetry", telemetry_file, telemetry_text),
            ("Pricing", pricing_file, pricing_text),
        )
        if text is not None
    ]
    bootstrap = {
        "metricsText": metrics_text,
        "telemetryText": telemetry_text,
        "pricingText": pricing_text,
        "sourceNames": source_names,
        "loadWarnings": load_warnings,
    }

    html = STATIC_DASHBOARD_FILE.read_text(encoding="utf-8")
    if _BOOTSTRAP_MARKER not in html:
        raise ValueError(f"Dashboard template is missing {_BOOTSTRAP_MARKER!r}.")
    bootstrap_json = (
        json.dumps(bootstrap, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    html = html.replace(
        _BOOTSTRAP_MARKER,
        _BOOTSTRAP_MARKER.replace("</script>", f"{bootstrap_json}</script>"),
        1,
    )

    directory = (output_directory or _dashboard_output_directory()).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    for asset in ("dashboard.js", "dashboard.css"):
        shutil.copyfile(STATIC_DASHBOARD_FILE.with_name(asset), directory / asset)
    snapshot = directory / "index.html"
    snapshot.write_text(html, encoding="utf-8")
    return snapshot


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
        warnings.append(
            "No metrics recorded yet. Run Auto Router to begin collecting history."
        )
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
        "usd_per_credit": USD_PER_CREDIT,
        "estimation_note": (
            "Estimated savings based on configured model rates; not verified or invoiced billing."
        ),
    }


def run_dashboard() -> int:
    dashboard_file = STATIC_DASHBOARD_FILE
    if not dashboard_file.is_file():
        print(f"Dashboard file not found: {dashboard_file}", file=sys.stderr)
        return 1

    try:
        dashboard_file = create_dashboard_snapshot()
    except (OSError, UnicodeError, ValueError) as exc:
        print(
            f"Could not prepare a local dashboard snapshot: {exc}. "
            "Opening the file-import fallback.",
            file=sys.stderr,
        )

    address = dashboard_file.as_uri()
    try:
        opened = webbrowser.open(address, new=2)
    except (webbrowser.Error, OSError) as exc:
        print(f"Could not open the dashboard in a browser: {exc}", file=sys.stderr)
        print(f"Open this file directly: {dashboard_file}", file=sys.stderr)
        return 1
    if not opened:
        print(
            f"Could not open a browser automatically. Open this file: {dashboard_file}",
            file=sys.stderr,
        )
        return 1
    return 0


__all__ = [
    "STATIC_DASHBOARD_FILE",
    "USD_PER_CREDIT",
    "create_dashboard_snapshot",
    "dashboard_payload",
    "run_dashboard",
]
