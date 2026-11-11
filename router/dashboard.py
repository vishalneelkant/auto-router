from __future__ import annotations

import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .gain import DEFAULT_PRICING_FILE, build_report_from_files


USD_PER_CREDIT = 0.01
STATIC_DASHBOARD_FILE = Path(__file__).resolve().parent / "static" / "index.html"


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
    "dashboard_payload",
    "run_dashboard",
]
