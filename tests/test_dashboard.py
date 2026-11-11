from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from router import cli as cli_module, dashboard as dashboard_module
from router.dashboard import (
    STATIC_DASHBOARD_FILE,
    USD_PER_CREDIT,
    create_dashboard_snapshot,
    dashboard_payload,
    run_dashboard,
)
from router.dispatcher import main as dispatcher_main


class DashboardTests(unittest.TestCase):
    def test_console_entrypoint_configures_utf8_before_dispatch(self):
        calls: list[str] = []
        with (
            mock.patch.object(
                cli_module,
                "configure_utf8_stdio",
                side_effect=lambda: calls.append("utf8"),
            ),
            mock.patch.object(
                cli_module, "main", side_effect=lambda: calls.append("dispatch") or 0
            ),
        ):
            self.assertEqual(cli_module.console_main(), 0)

        self.assertEqual(calls, ["utf8", "dispatch"])

    def _pricing_file(self, directory: Path) -> Path:
        pricing_file = directory / "pricing.yaml"
        pricing_file.write_text(
            """
version: 1
unit: credits_per_million_tokens
baseline_model: direct-model
models:
  direct-model:
    input: 500
    output: 2500
    cache_read: 50
    cache_write: 625
  worker-model:
    input: 25
    output: 200
    cache_read: 2.5
    cache_write: 0
""",
            encoding="utf-8",
        )
        return pricing_file

    def _event(
        self,
        *,
        model: str = "worker-model",
        timestamp: str = "2024-01-02T00:00:00Z",
    ) -> dict[str, object]:
        return {
            "profile": "bulk-reader",
            "operation": "read",
            "model": model,
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 200,
            "worker_output_tokens": 50,
            "returned_summary_tokens": 100,
            "timestamp": timestamp,
        }

    def test_gains_flag_opens_local_snapshot_without_changing_subcommands(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            snapshot = Path(temporary_directory) / "index.html"
            with (
                mock.patch(
                    "router.dashboard.create_dashboard_snapshot",
                    return_value=snapshot,
                ) as create_snapshot,
                mock.patch(
                    "router.dashboard.webbrowser.open", return_value=True
                ) as open_browser,
            ):
                self.assertEqual(dispatcher_main(["--gains"]), 0)

        create_snapshot.assert_called_once_with()
        open_browser.assert_called_once_with(snapshot.as_uri(), new=2)

    def test_launcher_reports_browser_failure_and_provides_file_path(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            snapshot = Path(temporary_directory) / "index.html"
            with (
                mock.patch(
                    "router.dashboard.create_dashboard_snapshot",
                    return_value=snapshot,
                ),
                mock.patch("router.dashboard.webbrowser.open", return_value=False),
                mock.patch("builtins.print") as print_message,
            ):
                self.assertEqual(run_dashboard(), 1)

        self.assertIn(str(snapshot), print_message.call_args.args[0])

    def test_snapshot_failure_opens_static_file_import_fallback(self):
        with (
            mock.patch(
                "router.dashboard.create_dashboard_snapshot",
                side_effect=OSError("snapshot directory is unavailable"),
            ),
            mock.patch(
                "router.dashboard.webbrowser.open", return_value=True
            ) as open_browser,
            mock.patch("builtins.print") as print_message,
        ):
            self.assertEqual(run_dashboard(), 0)

        open_browser.assert_called_once_with(STATIC_DASHBOARD_FILE.as_uri(), new=2)
        self.assertIn("file-import fallback", print_message.call_args.args[0])

    def test_snapshot_embeds_local_sources_and_escapes_script_content(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            metrics_file = directory / "metrics.jsonl"
            metrics_text = json.dumps({
                **self._event(),
                "note": "</script><script>window.injected = true</script>",
            }) + "\n"
            metrics_file.write_text(metrics_text, encoding="utf-8")
            telemetry_file = directory / "telemetry.jsonl"
            telemetry_text = json.dumps({"request_id": "one", "cache_hit": True}) + "\n"
            telemetry_file.write_text(telemetry_text, encoding="utf-8")
            pricing_file = self._pricing_file(directory)
            output_directory = directory / "snapshot"

            snapshot = create_dashboard_snapshot(
                metrics_file=metrics_file,
                telemetry_file=telemetry_file,
                pricing_file=pricing_file,
                output_directory=output_directory,
            )
            html = snapshot.read_text(encoding="utf-8")
            copied_assets = {
                asset: (snapshot.parent / asset).read_bytes()
                for asset in ("dashboard.js", "dashboard.css")
            }

        match = re.search(
            r'<script id="dashboard-bootstrap" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        bootstrap = json.loads(match.group(1))
        self.assertEqual(bootstrap["metricsText"], metrics_text)
        self.assertEqual(bootstrap["telemetryText"], telemetry_text)
        self.assertEqual(bootstrap["sourceNames"], [
            "Metrics: metrics.jsonl",
            "Telemetry: telemetry.jsonl",
            "Pricing: pricing.yaml",
        ])
        self.assertNotIn("</script><script>", html)
        for asset, copied_content in copied_assets.items():
            self.assertEqual(
                copied_content,
                STATIC_DASHBOARD_FILE.with_name(asset).read_bytes(),
            )

    def test_snapshot_uses_configured_paths_and_handles_empty_history(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            metrics_file = directory / "missing-metrics.jsonl"
            telemetry_file = directory / "missing-telemetry.jsonl"
            pricing_file = self._pricing_file(directory)
            with (
                mock.patch.object(
                    dashboard_module, "metrics_path", return_value=metrics_file
                ),
                mock.patch.object(
                    dashboard_module,
                    "default_telemetry_path",
                    return_value=telemetry_file,
                ),
                mock.patch.object(
                    dashboard_module, "DEFAULT_PRICING_FILE", pricing_file
                ),
            ):
                snapshot = create_dashboard_snapshot(
                    output_directory=directory / "snapshot"
                )
                html = snapshot.read_text(encoding="utf-8")
        match = re.search(
            r'<script id="dashboard-bootstrap" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        bootstrap = json.loads(match.group(1))
        self.assertIsNone(bootstrap["metricsText"])
        self.assertIsNone(bootstrap["telemetryText"])
        self.assertEqual(bootstrap["sourceNames"], ["Pricing: pricing.yaml"])
        self.assertIn('id="history-empty-state"', html)
        self.assertNotIn("manual-estimate", html)

    def test_static_dashboard_keeps_local_file_import_fallback(self):
        html = STATIC_DASHBOARD_FILE.read_text(encoding="utf-8")
        javascript = STATIC_DASHBOARD_FILE.with_name("dashboard.js").read_text(
            encoding="utf-8"
        )
        stylesheet = STATIC_DASHBOARD_FILE.with_name("dashboard.css").read_text(
            encoding="utf-8"
        )

        self.assertIn('type="file"', html)
        self.assertIn('data-file-role="metrics"', html)
        self.assertIn('data-file-role="telemetry"', html)
        self.assertIn('data-file-role="pricing"', html)
        self.assertIn('href="dashboard.css"', html)
        self.assertIn('src="dashboard.js"', html)
        self.assertIn('id="dashboard-bootstrap"', html)
        self.assertIn('id="refresh-button"', html)
        self.assertIn('id="history-empty-state"', html)
        self.assertNotIn("manual-estimate", html)
        self.assertIn('addEventListener("drop"', javascript)
        self.assertIn("selectedFiles.metrics.text()", javascript)
        self.assertNotIn("fetch(", javascript)
        self.assertNotIn("setInterval", javascript)
        self.assertIn("1 Copilot credit = $0.01 USD", html)
        self.assertIn("grid-template-columns: repeat(3", stylesheet)

    def test_dashboard_payload_uses_configured_rates_and_cent_conversion(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            metrics_file = directory / "metrics.jsonl"
            events = [
                self._event(timestamp="2024-01-02T00:00:00Z"),
                self._event(timestamp="2024-03-02T00:00:00Z"),
            ]
            metrics_file.write_text(
                "\n".join(json.dumps(event) for event in events) + "\n",
                encoding="utf-8",
            )

            payload = dashboard_payload(
                metrics_file=metrics_file,
                pricing_file=self._pricing_file(directory),
            )

        self.assertEqual(payload["event_count"], 2)
        self.assertEqual(payload["credits"]["records"], 2)
        self.assertAlmostEqual(payload["credits"]["direct_credits"], 1.5)
        self.assertAlmostEqual(payload["credits"]["routed_credits"], 0.53)
        self.assertAlmostEqual(payload["credits"]["credits_saved"], 0.97)
        self.assertEqual(
            [bucket["period_start"] for bucket in payload["trend"]],
            ["2024-01", "2024-03"],
        )
        self.assertEqual(payload["currency"], "USD")
        self.assertEqual(USD_PER_CREDIT, 0.01)
        self.assertEqual(payload["usd_per_credit"], 0.01)
        self.assertIn("not verified or invoiced billing", payload["estimation_note"])

    def test_missing_metrics_are_reported_without_claiming_zero_savings(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            payload = dashboard_payload(
                metrics_file=directory / "missing.jsonl",
                telemetry_file=directory / "missing-telemetry.jsonl",
                pricing_file=self._pricing_file(directory),
            )

        self.assertEqual(payload["event_count"], 0)
        self.assertIsNone(payload["credits"]["credits_saved"])
        self.assertTrue(
            any("No metrics recorded yet" in warning for warning in payload["warnings"])
        )

    def test_unpriced_models_are_excluded_and_reported(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            metrics_file = directory / "metrics.jsonl"
            metrics_file.write_text(
                json.dumps(self._event(model="unpriced-worker")) + "\n",
                encoding="utf-8",
            )
            payload = dashboard_payload(
                metrics_file=metrics_file,
                pricing_file=self._pricing_file(directory),
            )

        self.assertEqual(payload["credits"]["records"], 0)
        self.assertEqual(payload["credits"]["records_missing_model_pricing"], 1)
        self.assertIsNone(payload["credits"]["credits_saved"])
        self.assertTrue(
            any("unpriced-worker" in warning for warning in payload["warnings"])
        )

    def test_missing_pricing_file_is_reported_as_warning(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            metrics_file = directory / "metrics.jsonl"
            metrics_file.write_text(
                json.dumps(self._event()) + "\n",
                encoding="utf-8",
            )
            payload = dashboard_payload(
                metrics_file=metrics_file,
                pricing_file=directory / "missing-pricing.yaml",
            )

        self.assertIsNone(payload["credits"]["credits_saved"])
        self.assertTrue(
            any("Pricing file not found" in warning for warning in payload["warnings"])
        )


if __name__ == "__main__":
    unittest.main()
