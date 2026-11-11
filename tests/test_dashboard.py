from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from router import cli as cli_module
from router.dashboard import (
    REFRESH_INTERVAL_SECONDS,
    create_dashboard_server,
    dashboard_payload,
    run_dashboard,
)
from router.dispatcher import main as dispatcher_main


class DashboardTests(unittest.TestCase):
    def test_console_entrypoint_configures_utf8_before_dispatch(self):
        calls: list[str] = []
        with (
            mock.patch.object(
                cli_module, "configure_utf8_stdio", side_effect=lambda: calls.append("utf8")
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

    def _event(self, *, model: str = "worker-model", timestamp: str = "2024-01-02T00:00:00Z") -> dict:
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

    def test_gains_flag_launches_dashboard_without_changing_subcommands(self):
        with mock.patch("router.dashboard.run_dashboard", return_value=0) as run_dashboard:
            self.assertEqual(dispatcher_main(["--gains"]), 0)
        run_dashboard.assert_called_once_with()

    def test_run_dashboard_opens_the_loopback_url_in_a_browser(self):
        server = mock.MagicMock()
        server.server_port = 43210
        server.__enter__.return_value = server
        server.serve_forever.side_effect = KeyboardInterrupt
        with (
            mock.patch("router.dashboard.create_dashboard_server", return_value=server),
            mock.patch("router.dashboard.webbrowser.open", return_value=True) as open_browser,
        ):
            self.assertEqual(run_dashboard(), 0)

        open_browser.assert_called_once_with("http://127.0.0.1:43210/", new=2)
        server.__exit__.assert_called_once()

    def test_dashboard_payload_includes_all_history_and_monthly_chart_data(self):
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
        self.assertEqual(payload["refresh_interval_seconds"], REFRESH_INTERVAL_SECONDS)
        self.assertEqual(payload["currency"], "USD")
        self.assertEqual(payload["usd_per_credit"], 1)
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
        self.assertTrue(any("No metrics recorded yet" in warning for warning in payload["warnings"]))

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
        self.assertTrue(any("unpriced-worker" in warning for warning in payload["warnings"]))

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
        self.assertTrue(any("Pricing file not found" in warning for warning in payload["warnings"]))

    def test_http_dashboard_is_loopback_only_and_rejects_other_hosts(self):
        server = create_dashboard_server()
        self.assertEqual(server.server_address[0], "127.0.0.1")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=5
            )
            connection.request("GET", "/")
            page = connection.getresponse()
            body = page.read().decode("utf-8")
            self.assertEqual(page.status, 200)
            self.assertIn("Estimated savings", body)
            self.assertIn('data-refresh-ms="600000"', body)
            self.assertIn("window.setInterval(refreshDashboard, Number(document.body.dataset.refreshMs));", body)
            self.assertIn("Automatic refresh every 10 minutes.", body)
            self.assertIn('id="refresh-button"', body)
            self.assertIn(
                'document.getElementById("refresh-button").addEventListener("click", refreshDashboard);',
                body,
            )
            self.assertIn('fetch("/api/report", { cache: "no-store" })', body)
            self.assertIn(
                'document.getElementById("savings").textContent = money(data.credits.credits_saved);',
                body,
            )
            connection.close()

            endpoint_payload = {"event_count": 2, "credits": {"credits_saved": 0.97}}
            with mock.patch(
                "router.dashboard.dashboard_payload",
                return_value=endpoint_payload,
            ) as load_payload:
                connection = http.client.HTTPConnection(
                    "127.0.0.1", server.server_port, timeout=5
                )
                connection.request("GET", "/api/report")
                report = connection.getresponse()
                report_body = json.loads(report.read().decode("utf-8"))
                self.assertEqual(report.status, 200)
                self.assertEqual(report.getheader("Cache-Control"), "no-store")
                self.assertEqual(report_body, endpoint_payload)
                self.assertAlmostEqual(report_body["credits"]["credits_saved"], 0.97)
                load_payload.assert_called_once_with()
                connection.close()

            connection = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=5
            )
            connection.request(
                "GET",
                "/api/report",
                headers={"Host": f"attacker.example:{server.server_port}"},
            )
            denied = connection.getresponse()
            denied.read()
            self.assertEqual(denied.status, 403)
            connection.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
