import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import router_gain
from router import gain as gain_module


class RouterGainTests(unittest.TestCase):
    def test_loads_pricing_and_calculates_credit_savings(self):
        with tempfile.TemporaryDirectory() as directory:
            pricing_file = Path(directory) / "pricing.yaml"
            pricing_file.write_text(
                """
version: 1
unit: credits_per_million_tokens
baseline_model: claude-opus-4.8
models:
  gpt-5-mini:
    input: 25
    output: 200
    cache_read: 2.5
    cache_write: 0
  claude-opus-4.8:
    input: 500
    output: 2500
    cache_read: 50
    cache_write: 625
""",
                encoding="utf-8",
            )
            pricing = router_gain.load_pricing(pricing_file)
            report = router_gain.build_report(
                [
                    {
                        "profile": "bulk-reader",
                        "model": "gpt-5-mini",
                        "parent_model": "claude-opus-4.8",
                        "estimated_source_tokens": 5000,
                        "worker_input_tokens": 5500,
                        "worker_output_tokens": 600,
                        "returned_summary_tokens": 500,
                    }
                ],
                source_file=Path("metrics.jsonl"),
                read_result=router_gain.ReadResult([], 1, 0),
                pricing=pricing,
            )

        self.assertEqual(report["credits"]["records"], 1)
        self.assertAlmostEqual(report["credits"]["direct_credits"], 3.75)
        self.assertAlmostEqual(report["credits"]["routed_credits"], 1.5075)
        self.assertAlmostEqual(report["credits"]["credits_saved"], 2.2425)
        self.assertEqual(report["pricing"]["baseline_model"], "claude-opus-4.8")

    def test_configured_baseline_prices_event_without_parent_model(self):
        pricing = router_gain.PricingCatalog(
            models={
                "gpt-5-mini": router_gain.ModelPricing(25, 200, 2.5, 0),
                "claude-opus-4.8": router_gain.ModelPricing(500, 2500, 50, 625),
            },
            source_file=Path("pricing.yaml"),
            unit="credits_per_million_tokens",
            baseline_model="claude-opus-4.8",
        )
        event = {
            "model": "gpt-5-mini",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1000,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
        )

        self.assertEqual(report["credits"]["records"], 1)
        self.assertEqual(
            report["pricing"]["baseline_source"],
            "pricing_configuration",
        )

    def test_event_parent_model_precedes_configured_baseline(self):
        pricing = router_gain.PricingCatalog(
            models={
                "gpt-5-mini": router_gain.ModelPricing(25, 200, 2.5, 0),
                "event-parent": router_gain.ModelPricing(100, 200, 10, 20),
                "configured-parent": router_gain.ModelPricing(500, 2500, 50, 625),
            },
            source_file=Path("pricing.yaml"),
            unit="credits_per_million_tokens",
            baseline_model="configured-parent",
        )
        event = {
            "model": "gpt-5-mini",
            "parent_model": "event-parent",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1000,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
        )

        self.assertAlmostEqual(report["credits"]["direct_credits"], 0.12)

    def test_parent_override_precedes_event_and_configured_baseline(self):
        pricing = router_gain.PricingCatalog(
            models={
                "gpt-5-mini": router_gain.ModelPricing(25, 200, 2.5, 0),
                "event-parent": router_gain.ModelPricing(100, 200, 10, 20),
                "override-parent": router_gain.ModelPricing(300, 400, 30, 40),
                "configured-parent": router_gain.ModelPricing(500, 2500, 50, 625),
            },
            source_file=Path("pricing.yaml"),
            unit="credits_per_million_tokens",
            baseline_model="configured-parent",
        )
        event = {
            "model": "gpt-5-mini",
            "parent_model": "event-parent",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1000,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
            parent_model="override-parent",
        )

        self.assertAlmostEqual(report["credits"]["direct_credits"], 0.34)
        self.assertEqual(report["pricing"]["baseline_source"], "command_line")

    def test_rejects_unpriced_configured_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            pricing_file = Path(directory) / "pricing.yaml"
            pricing_file.write_text(
                """
version: 1
unit: credits_per_million_tokens
baseline_model: missing-model
models:
  gpt-5-mini:
    input: 25
    output: 200
    cache_read: 2.5
    cache_write: 0
""",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                ValueError,
                "Pricing baseline model is not configured",
            ):
                router_gain.load_pricing(pricing_file)

    def test_credit_report_requires_parent_model_pricing(self):
        pricing = router_gain.PricingCatalog(
            models={
                "gpt-5-mini": router_gain.ModelPricing(25, 200, 2.5, 0),
            },
            source_file=Path("pricing.yaml"),
            unit="credits_per_million_tokens",
        )
        event = {
            "model": "gpt-5-mini",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1000,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
        )

        self.assertEqual(report["credits"]["records"], 0)
        self.assertEqual(report["credits"]["records_missing_model_pricing"], 1)
        self.assertEqual(
            report["credits"]["unpriced_models"],
            ["unknown parent model"],
        )

    def test_credit_report_prices_cache_read_tokens(self):
        pricing = router_gain.PricingCatalog(
            models={
                "gpt-5-mini": router_gain.ModelPricing(25, 200, 2.5, 0),
                "claude-opus-4.8": router_gain.ModelPricing(500, 2500, 50, 625),
            },
            source_file=Path("pricing.yaml"),
            unit="credits_per_million_tokens",
        )
        event = {
            "model": "gpt-5-mini",
            "parent_model": "claude-opus-4.8",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1000,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
            "worker_cache_read_tokens": 500,
        }

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
        )

        self.assertEqual(report["credits"]["records"], 1)
        self.assertAlmostEqual(report["credits"]["routed_credits"], 0.28375)

    def test_normalizes_legacy_metrics_and_explains_net_overhead(self):
        event = {
            "profile": "bulk-reader",
            "model": "gpt-5-mini",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1000,
            "worker_output_tokens": 100,
            "estimated_primary_tokens_saved": 900,
            "estimated_total_token_change": 200,
        }

        record = router_gain.normalize_token_record(event)

        self.assertIsNotNone(record)
        self.assertEqual(record.returned_summary_tokens, 100)
        self.assertEqual(record.primary_context_avoided, 900)
        self.assertEqual(record.end_to_end_routed_tokens, 1200)
        self.assertEqual(record.net_tokens_saved, -200)

    def test_human_report_shows_compact_credit_summary(self):
        output = self._run(
            [
                {
                    "estimated_source_tokens": 1000,
                    "worker_input_tokens": 1000,
                    "worker_output_tokens": 100,
                    "returned_summary_tokens": 100,
                }
            ]
        )

        self.assertIn("Auto Router Credit Savings", output)
        self.assertIn("Tokens processed", output)
        self.assertIn("Total credits saved: N/A", output)
        self.assertNotIn("Data Quality", output)

    def test_reports_positive_end_to_end_savings(self):
        read_result = router_gain.ReadResult([], 1, 0)
        event = {
            "estimated_source_tokens": 2000,
            "worker_input_tokens": 300,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=read_result,
        )

        self.assertEqual(report["tokens"]["primary_context_avoided"], 1900)
        self.assertEqual(report["tokens"]["net_tokens_saved"], 1500)
        self.assertEqual(report["tokens"]["net_savings_percent"], 75)

    def test_estimates_cache_worker_tokens_from_uncached_records(self):
        events = [
            {
                "profile": "bulk-reader",
                "cache_hit": False,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "bulk-reader",
                "cache_hit": True,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 0,
                "worker_output_tokens": 0,
                "returned_summary_tokens": 100,
            },
        ]

        report = router_gain.build_report(
            events,
            source_file=Path("telemetry.jsonl"),
            read_result=router_gain.ReadResult(events, 2, 0),
        )

        self.assertEqual(report["cache"]["estimated_worker_tokens_avoided"], 500)
        self.assertEqual(report["tokens"]["net_tokens_saved"], 1300)

    def test_cache_estimate_uses_only_explicit_same_profile_misses(self):
        events = [
            {
                "profile": "bulk-reader",
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 900,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "bulk-writer",
                "cache_hit": False,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 700,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "bulk-reader",
                "cache_hit": True,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 0,
                "worker_output_tokens": 0,
                "returned_summary_tokens": 100,
            },
        ]

        report = router_gain.build_report(
            events,
            source_file=Path("telemetry.jsonl"),
            read_result=router_gain.ReadResult(events, 3, 0),
        )

        self.assertIsNone(report["cache"]["estimated_worker_tokens_avoided"])
        self.assertEqual(report["cache"]["estimated_records"], 0)

    def test_missing_fields_are_not_treated_as_zero(self):
        event = {"estimated_source_tokens": 1000}

        report = router_gain.build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult([event], 1, 0),
        )

        self.assertEqual(report["tokens"]["records"], 0)
        self.assertIsNone(report["tokens"]["net_tokens_saved"])
        self.assertEqual(
            report["data_quality"]["events_missing_complete_token_data"],
            1,
        )

    def test_reads_malformed_lines_with_quality_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text(
                '{"estimated_source_tokens":100}\nnot-json\n[]\n',
                encoding="utf-8",
            )

            result = router_gain.read_events_with_stats(metrics_file)

        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.non_empty_lines, 3)
        self.assertEqual(result.malformed_lines, 2)

    def test_reads_windows_utf8_bom_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text(
                '{"estimated_source_tokens":100}\n',
                encoding="utf-8-sig",
            )

            result = router_gain.read_events_with_stats(metrics_file)

        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.malformed_lines, 0)

    def test_filters_by_profile_and_relative_time(self):
        now = dt.datetime.now(dt.timezone.utc)
        events = [
            {
                "profile": "bulk-reader",
                "timestamp": now.isoformat(),
            },
            {
                "profile": "bulk-writer",
                "timestamp": now.isoformat(),
            },
            {
                "profile": "bulk-reader",
                "timestamp": (now - dt.timedelta(days=2)).isoformat(),
            },
        ]

        filtered = router_gain.filter_events(
            events,
            profile="bulk-reader",
            since=now - dt.timedelta(days=1),
        )

        self.assertEqual(len(filtered), 1)

    def test_json_output_matches_aggregate_values(self):
        output = self._run(
            [
                {
                    "profile": "bulk-reader",
                    "estimated_source_tokens": 1000,
                    "worker_input_tokens": 200,
                    "worker_output_tokens": 100,
                    "returned_summary_tokens": 100,
                }
            ],
            "--json",
        )

        report = json.loads(output)
        self.assertEqual(report["tokens"]["primary_context_avoided"], 900)
        self.assertEqual(report["tokens"]["net_tokens_saved"], 600)
        self.assertIn("bulk-reader", report["by_profile"])

    def test_reads_empty_metrics_file(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "missing.jsonl"
            self.assertEqual(router_gain.read_events(metrics_file), [])

    def test_empty_json_output_is_machine_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text("", encoding="utf-8")
            output = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                [
                    "router_gain.py",
                    "--metrics-file",
                    str(metrics_file),
                    "--json",
                ],
            ), redirect_stdout(output):
                exit_code = router_gain.main()

        report = json.loads(output.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["event_count"], 0)
        self.assertIsNone(report["tokens"]["net_tokens_saved"])
        self.assertEqual(report["writer_usage"]["status"], "not_used")
        self.assertEqual(report["writer_usage"]["attempted_count"], 0)
        self.assertEqual(report["credits_by_profile"]["bulk-writer"]["records"], 0)
        self.assertIsNone(report["credits_by_profile"]["bulk-writer"]["credits_saved"])

    def test_empty_human_report_shows_zero_writer_row(self):
        output = self._run([])

        writer_row = next(line for line in output.splitlines() if line.startswith("bulk-writer"))
        self.assertRegex(writer_row, r"bulk-writer\s+0\s+0\s+N/A\s+N/A\s+N/A")
        self.assertIn("not used in this window", output)

    def test_writer_recommendations_are_not_executions(self):
        report = json.loads(self._run([
            {
                "event_type": "profile_recommendation",
                "profile": "bulk-writer",
                "request_id": "recommendation-1",
            },
        ], "--json"))

        self.assertEqual(report["writer_usage"]["status"], "recommended_only")
        self.assertEqual(report["writer_usage"]["recommendation_count"], 1)
        self.assertEqual(report["writer_usage"]["attempted_count"], 0)
        self.assertEqual(report["writer_usage"]["successful_generated_count"], 0)
        self.assertEqual(report["tokens"]["records"], 0)
        self.assertEqual(report["data_quality"]["events_missing_complete_token_data"], 0)

    def test_writer_attempt_fallback_and_cache_statuses(self):
        for result, status, cached, fallback in (
            ({}, "attempted_or_fallback", 0, 0),
            ({"route_status": "fallback", "validation_failed": True},
             "attempted_or_fallback", 0, 1),
            ({"route_status": "worker", "cache_hit": False},
             "successful_generated", 0, 0),
            ({"route_status": "worker", "cache_hit": True}, "cached", 1, 0),
        ):
            with self.subTest(result=result):
                events = [{
                    "event_type": "route_attempt",
                    "route": "bulk-writer",
                    "request_id": "writer-1",
                }]
                if result:
                    events.append({
                        "event_type": "route_result",
                        "profile": "bulk-writer",
                        "request_id": "writer-1",
                        **result,
                    })
                report = json.loads(self._run(events, "--json"))
                usage = report["writer_usage"]
                self.assertEqual(usage["status"], status)
                self.assertEqual(usage["attempted_count"], 1)
                self.assertEqual(usage["cached_count"], cached)
                self.assertEqual(usage["fallback_count"], fallback)
                self.assertEqual(
                    usage["validation_failure_count"],
                    int(result.get("validation_failed", False)),
                )
                self.assertEqual(report["credits_by_profile"]["bulk-writer"]["records"], 0)
                self.assertIsNone(report["credits"]["credits_saved"])

    def test_dispatcher_writer_attempt_cannot_claim_generation_or_cache_success(self):
        for merge in (False, True):
            for fallback in (False, True):
                with self.subTest(merge=merge, fallback=fallback):
                    events = [{
                        "event_type": "route_attempt",
                        "request_id": "claude-writer-1",
                        "profile": "bulk-writer",
                        "route": "bulk-writer",
                        "route_status": "worker",
                        "worker_backend": "claude_code_cli",
                    }]
                    if fallback:
                        events.append({
                            "event_type": "route_result",
                            "request_id": "claude-writer-1",
                            "profile": "bulk-writer",
                            "route_status": "fallback",
                            "worker_backend": "claude_code_cli",
                            "fallback_used": True,
                            "success": False,
                        })
                    if merge:
                        events = gain_module.merge_events([], events)
                        attempts = [
                            observation
                            for observation in events[0]["_writer_lifecycle"]
                            if observation["event_type"] == "route_attempt"
                        ]
                        self.assertEqual(len(attempts), 1)
                        self.assertEqual(attempts[0]["route_status"], "worker")
                        self.assertEqual(attempts[0]["worker_backend"], "claude_code_cli")
                    report = router_gain.build_report(
                        events, source_file=Path("telemetry.jsonl"),
                        read_result=router_gain.ReadResult(events, len(events), 0),
                    )

                    usage = report["writer_usage"]
                    self.assertEqual(usage["status"], "attempted_or_fallback")
                    self.assertEqual(usage["attempted_count"], 1)
                    self.assertEqual(usage["successful_generated_count"], 0)
                    self.assertEqual(usage["cached_count"], 0)
                    self.assertEqual(usage["fallback_count"], int(fallback))
                    self.assertEqual(report["tokens"]["records"], 0)
                    self.assertIsNone(report["credits"]["credits_saved"])

    def test_merging_preserves_writer_lifecycle_without_duplicate_token_records(self):
        metrics = [{
            "request_id": "writer-1",
            "profile": "bulk-writer",
            "operation": "generate",
            "route_status": "worker",
            "success": True,
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 200,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 700,
        }]
        telemetry = [
            {"event_type": "profile_recommendation", "profile": "bulk-writer",
             "request_id": "writer-1"},
            {"event_type": "route_attempt", "route": "bulk-writer",
             "request_id": "writer-1"},
            {"event_type": "route_result", "profile": "bulk-writer",
             "request_id": "writer-1", "route_status": "worker", "cache_hit": False},
        ]
        merged = gain_module.merge_events(metrics, telemetry)
        report = router_gain.build_report(
            merged, source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult(merged, 4, 0),
        )

        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["event_type"], "route_result")
        self.assertEqual(
            {event.get("event_type") for event in merged[0]["_writer_lifecycle"]},
            {"profile_recommendation", "route_attempt", "route_result", None},
        )
        self.assertEqual(report["tokens"]["records"], 1)
        self.assertEqual(report["writer_usage"]["recommendation_count"], 1)
        self.assertEqual(report["writer_usage"]["attempted_count"], 1)
        self.assertEqual(report["writer_usage"]["successful_generated_count"], 1)
        self.assertIsNone(report["credits"]["credits_saved"])

    def test_cached_lifecycle_is_not_new_generation_when_metrics_omit_cache_state(self):
        events = gain_module.merge_events(
            [{"request_id": "writer-1", "profile": "bulk-writer",
              "route_status": "worker", "success": True}],
            [{"request_id": "writer-1", "profile": "bulk-writer",
              "event_type": "route_result", "route_status": "worker", "cache_hit": True}],
        )
        report = router_gain.build_report(
            events, source_file=Path("metrics.jsonl"),
            read_result=router_gain.ReadResult(events, 2, 0),
        )

        self.assertEqual(report["writer_usage"]["status"], "cached")
        self.assertEqual(report["writer_usage"]["cached_count"], 1)
        self.assertEqual(report["writer_usage"]["successful_generated_count"], 0)

    def test_default_report_includes_writer_telemetry_beside_existing_metrics(self):
        metrics = [{
            "request_id": "reader-1", "profile": "bulk-reader",
            "success": True, "duration_ms": 10,
            "estimated_source_tokens": 1000, "worker_input_tokens": 200,
            "worker_output_tokens": 100, "returned_summary_tokens": 100,
        }]
        telemetry = [
            {"event_type": "route_result", "request_id": "reader-1",
             "profile": "bulk-reader", "success": False, "duration_ms": 2000},
            {"event_type": "profile_recommendation", "request_id": "writer-1",
             "profile": "bulk-writer"},
            {"event_type": "route_attempt", "request_id": "writer-1",
             "route": "bulk-writer"},
            {"event_type": "route_result", "request_id": "writer-1",
             "profile": "bulk-writer", "route_status": "fallback",
             "validation_failed": True},
        ]
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            telemetry_file = Path(directory) / "telemetry.jsonl"
            for path, events in ((metrics_file, metrics), (telemetry_file, telemetry)):
                path.write_text(
                    "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
                )
            output = io.StringIO()
            with (
                mock.patch.object(gain_module, "metrics_path", return_value=metrics_file),
                mock.patch.object(gain_module, "default_telemetry_path", return_value=telemetry_file),
                redirect_stdout(output),
            ):
                exit_code = gain_module.run_report(["--json"])

        self.assertEqual(exit_code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["event_count"], 2)
        self.assertEqual(report["writer_usage"]["status"], "attempted_or_fallback")
        self.assertEqual(report["writer_usage"]["recommendation_count"], 1)
        self.assertEqual(report["writer_usage"]["attempted_count"], 1)
        self.assertEqual(report["writer_usage"]["fallback_count"], 1)
        self.assertEqual(report["operations"]["success_count"], 1)
        self.assertEqual(report["operations"]["average_duration_ms"], 10)
        self.assertEqual(report["tokens"]["net_tokens_saved"], 600)

    def test_explicit_telemetry_file_merges_writer_success_only_once(self):
        events = [{
            "request_id": "writer-1", "profile": "bulk-writer", "operation": "generate",
            "route_status": "worker", "success": True,
            "estimated_source_tokens": 1000, "worker_input_tokens": 200,
            "worker_output_tokens": 100, "returned_summary_tokens": 700,
        }]
        telemetry = [
            {"event_type": "route_attempt", "request_id": "writer-1", "route": "bulk-writer"},
            {"event_type": "route_result", "request_id": "writer-1",
             "profile": "bulk-writer", "route_status": "worker", "cache_hit": False},
        ]
        with tempfile.TemporaryDirectory() as directory:
            telemetry_file = Path(directory) / "telemetry.jsonl"
            telemetry_file.write_text(
                "".join(json.dumps(event) + "\n" for event in telemetry), encoding="utf-8"
            )
            output = self._run(events, "--telemetry-file", str(telemetry_file), "--json")
        report = json.loads(output)

        self.assertEqual(report["event_count"], 1)
        self.assertEqual(report["tokens"]["records"], 1)
        self.assertEqual(report["writer_usage"]["attempted_count"], 1)
        self.assertEqual(report["writer_usage"]["successful_generated_count"], 1)
        self.assertIsNone(report["credits"]["credits_saved"])

    def _run(self, events: list[dict], *arguments: str) -> str:
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text(
                "".join(json.dumps(event) + "\n" for event in events),
                encoding="utf-8",
            )
            output = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                [
                    "router_gain.py",
                    "--metrics-file",
                    str(metrics_file),
                    *arguments,
                ],
            ), redirect_stdout(output):
                exit_code = router_gain.main()

        self.assertEqual(exit_code, 0)
        return output.getvalue()


if __name__ == "__main__":
    unittest.main()
