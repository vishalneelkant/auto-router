import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from router.gain import (
    ModelPricing,
    PricingCatalog,
    ReadResult,
    build_report,
    filter_events,
    load_pricing,
    merge_events,
    normalize_token_record,
    parse_since,
    parse_until,
    print_human_report,
    read_events_with_stats,
    run_report,
)


def _make_pricing(
    *,
    baseline: str = "claude-opus-4.8",
    extra: dict | None = None,
    aliases: dict[str, str] | None = None,
) -> PricingCatalog:
    models = {
        "gpt-5-mini": ModelPricing(25, 200, 2.5, 0),
        "claude-haiku-4-5": ModelPricing(20, 80, 2, 25),
        "claude-sonnet-4.6": ModelPricing(150, 600, 15, 0),
        "claude-opus-4.8": ModelPricing(500, 2500, 50, 625),
    }
    if extra:
        models.update(extra)
    return PricingCatalog(
        models=models,
        source_file=Path("pricing.yaml"),
        unit="credits_per_million_tokens",
        baseline_model=baseline,
        aliases=aliases or {},
    )


class TestModelPricing(unittest.TestCase):
    def test_new_models_in_pricing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            pricing_file = Path(directory) / "pricing.yaml"
            pricing_file.write_text(
                """
version: 1
unit: credits_per_million_tokens
baseline_model: claude-opus-4.8
aliases:
  haiku: claude-haiku-4-5
models:
  claude-haiku-4-5:
    input: 20
    output: 80
    cache_read: 2
    cache_write: 25
  claude-sonnet-4.6:
    input: 150
    output: 600
    cache_read: 15
    cache_write: 0
  claude-opus-4.8:
    input: 500
    output: 2500
    cache_read: 50
    cache_write: 625
""",
                encoding="utf-8",
            )
            pricing = load_pricing(pricing_file)

        self.assertIn("claude-haiku-4-5", pricing.models)
        self.assertIn("claude-sonnet-4.6", pricing.models)
        self.assertEqual(pricing.models["claude-haiku-4-5"].input, 20)
        self.assertEqual(pricing.models["claude-sonnet-4.6"].input, 150)
        self.assertEqual(pricing.get("haiku").input, 20)

    def test_cli_model_alias_is_priced_in_credit_report(self):
        pricing = _make_pricing(aliases={"sonnet": "claude-sonnet-4.6"})
        event = {
            "model": "sonnet",
            "parent_model": "claude-opus-4.8",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1200,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }

        report = build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult([event], 1, 0),
            pricing=pricing,
        )

        self.assertEqual(report["credits"]["records"], 1)
        self.assertEqual(report["credits"]["records_missing_model_pricing"], 0)

    def test_repository_pricing_aliases_resolve_to_configured_models(self):
        pricing_file = Path(__file__).resolve().parents[1] / "config" / "model_pricing.yaml"
        pricing = load_pricing(pricing_file)
        expected_aliases = {
            "haiku": "claude-haiku-4-5",
            "sonnet": "claude-sonnet-4.6",
            "opus": "claude-opus-4.8",
        }
        for alias, model in expected_aliases.items():
            with self.subTest(alias=alias):
                self.assertEqual(pricing.aliases[alias], model)
                self.assertIs(pricing.get(alias), pricing.models[model])

    def test_repository_gpt_pricing_matches_configured_rates(self):
        pricing_file = Path(__file__).resolve().parents[1] / "config" / "model_pricing.yaml"
        pricing = load_pricing(pricing_file)
        expected_rates = {
            "gpt-6-luna": (10, 50, 1, 12.5),
            "gpt-6.1-sol": (200, 1000, 10, 250),
        }
        for model, expected in expected_rates.items():
            with self.subTest(model=model):
                rates = pricing.models[model]
                self.assertEqual(
                    (rates.input, rates.output, rates.cache_read, rates.cache_write),
                    expected,
                )

    def test_unpriced_worker_model_is_excluded_and_named_in_human_report(self):
        pricing = _make_pricing()
        event = {
            "profile": "bulk-reader",
            "model": "unlisted-worker-model",
            "parent_model": "claude-opus-4.8",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 1200,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 100,
        }
        report = build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult([event], 1, 0),
            pricing=pricing,
        )

        self.assertEqual(report["credits"]["records"], 0)
        self.assertEqual(report["credits"]["records_missing_model_pricing"], 1)
        self.assertEqual(report["credits"]["unpriced_models"], ["unlisted-worker-model"])
        self.assertIsNone(report["credits"]["credits_saved"])

        buf = io.StringIO()
        with redirect_stdout(buf):
            print_human_report(report)
        output = buf.getvalue()
        self.assertIn("Excluded from credits: 1 record(s)", output)
        self.assertIn("unlisted-worker-model", output)
        self.assertIn("verified rate or pricing alias", output)
        self.assertNotIn("--parent-model", output)


class TestOperationField(unittest.TestCase):
    def test_operation_extracted_when_different_from_profile(self):
        event = {
            "profile": "bulk-reader",
            "operation": "read",
            "model": "claude-haiku-4-5",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 200,
            "worker_output_tokens": 50,
            "returned_summary_tokens": 100,
        }
        record = normalize_token_record(event)
        self.assertIsNotNone(record)
        self.assertEqual(record.operation, "read")
        self.assertEqual(record.profile, "bulk-reader")

    def test_operation_defaults_to_unknown_when_same_as_profile(self):
        event = {
            "profile": "bulk-reader",
            "operation": "bulk-reader",
            "model": "claude-haiku-4-5",
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 200,
            "worker_output_tokens": 50,
            "returned_summary_tokens": 100,
        }
        record = normalize_token_record(event)
        self.assertIsNotNone(record)
        self.assertEqual(record.operation, "unknown")

    def test_by_operation_group_in_report(self):
        events = [
            {
                "profile": "bulk-reader",
                "operation": "read",
                "model": "claude-haiku-4-5",
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "bulk-reader",
                "operation": "search",
                "model": "claude-haiku-4-5",
                "estimated_source_tokens": 2000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 200,
            },
        ]
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 2, 0),
        )
        self.assertIn("by_operation", report)
        self.assertIn("read", report["by_operation"])
        self.assertIn("search", report["by_operation"])


class TestFilterEventsUntil(unittest.TestCase):
    def test_until_excludes_events_after_cutoff(self):
        now = dt.datetime.now(dt.timezone.utc)
        events = [
            {"profile": "bulk-reader", "timestamp": (now - dt.timedelta(hours=2)).isoformat()},
            {"profile": "bulk-reader", "timestamp": (now + dt.timedelta(hours=2)).isoformat()},
            {"profile": "bulk-reader", "timestamp": now.isoformat()},
        ]
        filtered = filter_events(events, until=now + dt.timedelta(hours=1))
        self.assertEqual(len(filtered), 2)

    def test_since_and_until_window(self):
        now = dt.datetime.now(dt.timezone.utc)
        events = [
            {"timestamp": (now - dt.timedelta(days=3)).isoformat()},
            {"timestamp": (now - dt.timedelta(days=1)).isoformat()},
            {"timestamp": now.isoformat()},
        ]
        filtered = filter_events(
            events,
            since=now - dt.timedelta(days=2),
            until=now - dt.timedelta(hours=1),
        )
        self.assertEqual(len(filtered), 1)


class TestMissingFieldDiagnosis(unittest.TestCase):
    def test_missing_source_tokens_counted(self):
        event = {"worker_input_tokens": 100, "worker_output_tokens": 50}
        report = build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult([event], 1, 0),
        )
        self.assertEqual(report["data_quality"]["missing_source_tokens"], 1)
        self.assertEqual(report["data_quality"]["missing_worker_input_tokens"], 0)
        self.assertEqual(report["data_quality"]["missing_returned_summary_tokens"], 0)

    def test_missing_worker_tokens_counted(self):
        event = {"estimated_source_tokens": 1000}
        report = build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult([event], 1, 0),
        )
        self.assertEqual(report["data_quality"]["missing_source_tokens"], 0)
        self.assertEqual(report["data_quality"]["missing_worker_input_tokens"], 1)
        self.assertEqual(report["data_quality"]["missing_returned_summary_tokens"], 0)

    def test_missing_returned_tokens_counted(self):
        event = {
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 200,
            "worker_output_tokens": 50,
        }
        report = build_report(
            [event],
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult([event], 1, 0),
        )
        self.assertEqual(report["data_quality"]["missing_returned_summary_tokens"], 1)


class TestEstimatedFallbackCost(unittest.TestCase):
    def test_estimated_fallback_cost_computed(self):
        events = [
            {
                "profile": "bulk-reader",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "fallback_used": True,
                "estimated_source_tokens": 2000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 200,
            },
        ]
        pricing = _make_pricing()
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 1, 0),
            pricing=pricing,
        )
        cost = report["operations"]["estimated_fallback_cost"]
        self.assertIsNotNone(cost)
        self.assertGreater(cost, 0)

    def test_no_fallback_cost_when_no_fallbacks(self):
        events = [
            {
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            },
        ]
        pricing = _make_pricing()
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 1, 0),
            pricing=pricing,
        )
        self.assertIsNone(report["operations"]["estimated_fallback_cost"])


class TestCacheCredits(unittest.TestCase):
    def test_cache_credits_saved_computed(self):
        events = [
            {
                "profile": "bulk-reader",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "cache_hit": False,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "bulk-reader",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "cache_hit": True,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 0,
                "worker_output_tokens": 0,
                "returned_summary_tokens": 100,
            },
        ]
        pricing = _make_pricing()
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 2, 0),
            pricing=pricing,
        )
        self.assertIsNotNone(report["cache"]["cache_credits_saved"])
        self.assertGreater(report["cache"]["cache_credits_saved"], 0)
        self.assertEqual(report["tokens"]["records"], 2)
        self.assertEqual(report["tokens"]["net_tokens_saved"], 1300)
        self.assertEqual(report["cache"]["estimated_worker_tokens_avoided"], 500)


class TestGroupBy(unittest.TestCase):
    def test_group_by_day_produces_trend(self):
        now = dt.datetime.now(dt.timezone.utc)
        events = [
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
                "timestamp": now.isoformat(),
            },
            {
                "estimated_source_tokens": 2000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 200,
                "timestamp": (now - dt.timedelta(days=1)).isoformat(),
            },
        ]
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 2, 0),
            group_by="day",
        )
        self.assertIn("trend", report)
        self.assertEqual(len(report["trend"]), 2)
        self.assertEqual(report["trend"][0]["group_by"], "day")

    def test_group_by_week_buckets_same_week(self):
        monday = dt.datetime(2026, 9, 21, 12, 0, 0, tzinfo=dt.timezone.utc)
        friday = dt.datetime(2026, 9, 25, 12, 0, 0, tzinfo=dt.timezone.utc)
        events = [
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
                "timestamp": monday.isoformat(),
            },
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
                "timestamp": friday.isoformat(),
            },
        ]
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 2, 0),
            group_by="week",
        )
        self.assertIn("trend", report)
        self.assertEqual(len(report["trend"]), 1)
        self.assertEqual(report["trend"][0]["tokens"]["records"], 2)


class TestMergeEvents(unittest.TestCase):
    def test_merges_by_request_id(self):
        metrics = [
            {
                "request_id": "abc",
                "worker_input_tokens": 100,
                "estimated_source_tokens": 500,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 80,
            }
        ]
        telemetry = [
            {
                "request_id": "abc",
                "duration_ms": 1234,
                "fallback_used": False,
            }
        ]
        merged = merge_events(metrics, telemetry)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["duration_ms"], 1234)
        self.assertEqual(merged[0]["worker_input_tokens"], 100)

    def test_events_without_request_id_kept(self):
        metrics = [{"worker_input_tokens": 100, "estimated_source_tokens": 500,
                    "worker_output_tokens": 50, "returned_summary_tokens": 80}]
        telemetry = [{"duration_ms": 999}]
        merged = merge_events(metrics, telemetry)
        self.assertEqual(len(merged), 2)


class TestDynamicProfileReport(unittest.TestCase):
    def test_human_report_shows_all_profiles(self):
        events = [
            {
                "profile": "bulk-reader",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "custom-profile",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "estimated_source_tokens": 2000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 200,
            },
        ]
        pricing = _make_pricing()
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 2, 0),
            pricing=pricing,
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_human_report(report)
        output = buf.getvalue()
        self.assertIn("bulk-reader", output)
        self.assertIn("custom-profile", output)
        self.assertNotIn("Excluded from credits", output)

    def test_data_quality_warning_shown_when_missing(self):
        events = [
            {"estimated_source_tokens": 1000},
            {
                "estimated_source_tokens": 500,
                "worker_input_tokens": 100,
                "worker_output_tokens": 30,
                "returned_summary_tokens": 50,
            },
        ]
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 2, 0),
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_human_report(report)
        self.assertIn("Data Quality", buf.getvalue())

    def test_data_quality_warning_not_shown_when_clean(self):
        events = [
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            },
        ]
        report = build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, 1, 0),
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_human_report(report)
        self.assertNotIn("Data Quality", buf.getvalue())


class TestWriterAccounting(unittest.TestCase):
    def _event(self, **overrides):
        return {
            "request_id": "writer-1",
            "profile": "bulk-writer",
            "operation": "generate",
            "model": "claude-haiku-4-5",
            "parent_model": "claude-opus-4.8",
            "worker_backend": "copilot_cli",
            "token_source": "estimated_characters",
            "route_status": "worker",
            "success": True,
            "cache_hit": False,
            "estimated_source_tokens": 1000,
            "worker_input_tokens": 200,
            "worker_output_tokens": 100,
            "returned_summary_tokens": 700,
            "candidate_tokens": 650,
            "artifact_count": 2,
            **overrides,
        }

    def _comparison(self, **overrides):
        return {
            "comparison_basis": "matched_generation",
            "direct_input_tokens": 1000,
            "direct_output_tokens": 200,
            "parent_review_input_tokens": 100,
            "parent_application_output_tokens": 100,
            **overrides,
        }

    def _report(self, events):
        return build_report(
            events,
            source_file=Path("metrics.jsonl"),
            read_result=ReadResult(events, len(events), 0),
            pricing=_make_pricing(),
        )

    def test_successful_generation_without_comparison_is_not_reader_savings(self):
        event = self._event()
        record = normalize_token_record(event)
        report = self._report([event])

        self.assertIsNone(record.direct_input_tokens)
        self.assertIsNone(record.parent_review_input_tokens)
        self.assertIsNone(record.primary_context_avoided)
        self.assertIsNone(record.net_tokens_saved)
        self.assertEqual(report["writer_usage"]["status"], "successful_generated")
        self.assertIsNone(report["credits"]["credits_saved"])
        self.assertEqual(report["credits"]["records_missing_generation_comparison"], 1)
        self.assertEqual(report["credits"]["records_missing_model_pricing"], 0)
        self.assertIsNone(report["tokens"]["net_tokens_saved"])
        self.assertIsNone(report["by_profile"]["bulk-writer"]["primary_context_avoided"])
        self.assertIsNone(report["by_operation"]["generate"]["net_savings_percent"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_human_report(report)
        self.assertIn("Writer savings: N/A", buf.getvalue())
        self.assertIn("parent review/application tokens", buf.getvalue())
        self.assertNotIn("Excluded from credits", buf.getvalue())

    def test_generate_operation_also_requires_generation_evidence(self):
        report = self._report([self._event(profile="custom-generator")])

        self.assertIsNone(report["credits"]["credits_saved"])
        self.assertIsNone(report["by_profile"]["custom-generator"]["net_tokens_saved"])
        self.assertEqual(report["credits"]["records_missing_generation_comparison"], 1)

    def test_writer_profile_without_operation_is_still_generation(self):
        event = self._event()
        del event["operation"]
        report = self._report([event])

        self.assertIsNone(report["tokens"]["primary_context_avoided"])
        self.assertEqual(report["credits"]["records_missing_generation_comparison"], 1)

    def test_matched_comparison_reports_positive_and_negative_savings(self):
        for review_tokens, expected_routed, expected_saved in (
            (100, 0.312, 0.688),
            (3000, 1.762, -0.762),
        ):
            with self.subTest(review_tokens=review_tokens):
                report = self._report([
                    self._event(**self._comparison(parent_review_input_tokens=review_tokens))
                ])
                credits = report["credits"]
                self.assertEqual(credits["records"], 1)
                self.assertAlmostEqual(credits["direct_credits"], 1.0)
                self.assertAlmostEqual(credits["routed_credits"], expected_routed)
                self.assertAlmostEqual(credits["credits_saved"], expected_saved)
                self.assertAlmostEqual(credits["savings_percent"], expected_saved * 100)
                self.assertEqual(credits["records_missing_generation_comparison"], 0)
                self.assertIsNone(report["tokens"]["net_tokens_saved"])

    def test_missing_comparison_fields_are_not_defaulted_to_zero(self):
        for field in self._comparison():
            with self.subTest(field=field):
                evidence = self._comparison()
                del evidence[field]
                report = self._report([self._event(**evidence)])
                self.assertIsNone(report["credits"]["credits_saved"])
                self.assertEqual(
                    report["credits"]["records_missing_generation_comparison"], 1
                )
                self.assertEqual(report["credits"]["records_missing_model_pricing"], 0)

    def test_invalid_comparison_values_and_unmatched_basis_are_rejected(self):
        for value in (True, -1, float("nan"), float("inf"), "not measured"):
            with self.subTest(value=value):
                report = self._report([
                    self._event(**self._comparison(direct_input_tokens=value))
                ])
                self.assertIsNone(report["credits"]["credits_saved"])
                self.assertEqual(
                    report["credits"]["records_missing_generation_comparison"], 1
                )
        report = self._report([
            self._event(**self._comparison(comparison_basis="estimated_generation"))
        ])
        self.assertIsNone(report["credits"]["credits_saved"])

    def test_explicit_zero_measurements_are_valid_comparison_evidence(self):
        evidence = {
            key: 0 if key != "comparison_basis" else value
            for key, value in self._comparison().items()
        }
        report = self._report([self._event(**evidence)])

        self.assertEqual(report["credits"]["records"], 1)
        self.assertEqual(report["credits"]["direct_credits"], 0)
        self.assertAlmostEqual(report["credits"]["credits_saved"], -0.012)
        self.assertIsNone(report["credits"]["savings_percent"])

    def test_missing_pricing_is_distinct_from_missing_generation_comparison(self):
        for evidence, missing_baseline, missing_pricing in (
            ({}, 1, 0),
            (self._comparison(), 0, 1),
        ):
            with self.subTest(evidence=evidence):
                report = self._report([self._event(model="unpriced-worker", **evidence)])
                self.assertEqual(
                    report["credits"]["records_missing_generation_comparison"],
                    missing_baseline,
                )
                self.assertEqual(
                    report["credits"]["records_missing_model_pricing"], missing_pricing
                )
                self.assertEqual(
                    report["credits"]["unpriced_models"],
                    ["unpriced-worker"] if missing_pricing else [],
                )
                self.assertIsNone(report["credits"]["credits_saved"])

    def test_mixed_writer_does_not_change_reader_savings_or_cache_estimates(self):
        reader = self._event(
            request_id="reader-1", profile="bulk-reader", operation="read",
            returned_summary_tokens=100,
        )
        reader_report = self._report([reader])
        report = self._report([reader, self._event()])

        for key in ("primary_context_avoided", "primary_reduction_percent",
                    "net_tokens_saved", "net_savings_percent"):
            self.assertEqual(report["tokens"][key], reader_report["tokens"][key])
        for key in ("direct_credits", "routed_credits", "credits_saved", "savings_percent"):
            self.assertEqual(report["credits"][key], reader_report["credits"][key])
        self.assertEqual(
            report["by_profile"]["bulk-reader"],
            reader_report["by_profile"]["bulk-reader"],
        )
        self.assertIsNone(report["by_profile"]["bulk-writer"]["net_tokens_saved"])

        cached_writer = self._event(
            request_id="writer-cached", cache_hit=True,
            worker_input_tokens=0, worker_output_tokens=0,
        )
        report = self._report([reader, self._event(), cached_writer])
        self.assertEqual(report["cache"]["token_records"], 0)
        self.assertIsNone(report["cache"]["cache_credits_saved"])
        self.assertIsNone(report["cache"]["estimated_worker_tokens_avoided"])
        self.assertEqual(report["writer_usage"]["cached_count"], 1)


class TestRunReport(unittest.TestCase):
    def _run(self, events: list[dict], *arguments: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text(
                "".join(json.dumps(event) + "\n" for event in events),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                exit_code = run_report([
                    "--metrics-file", str(metrics_file),
                    *arguments,
                ])
        return exit_code, buf.getvalue()

    def test_run_report_json(self):
        events = [
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            }
        ]
        exit_code, output = self._run(events, "--json")
        self.assertEqual(exit_code, 0)
        report = json.loads(output)
        self.assertEqual(report["tokens"]["records"], 1)

    def test_run_report_json_keeps_structured_unpriced_fields(self):
        events = [
            {
                "profile": "bulk-reader",
                "model": "unlisted-worker-model",
                "parent_model": "claude-opus-4.8",
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 1200,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 100,
            }
        ]
        exit_code, output = self._run(events, "--json")

        self.assertEqual(exit_code, 0)
        report = json.loads(output)
        self.assertEqual(report["credits"]["records_missing_model_pricing"], 1)
        self.assertEqual(report["credits"]["unpriced_models"], ["unlisted-worker-model"])
        self.assertNotIn("Excluded from credits", output)

    def test_run_report_human(self):
        events = [
            {
                "profile": "bulk-reader",
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            }
        ]
        exit_code, output = self._run(events)
        self.assertEqual(exit_code, 0)
        self.assertIn("Auto Router Credit Savings", output)
        self.assertIn("Net tokens saved vs direct:", output)

    def test_run_report_human_explains_cache_hits_are_included(self):
        events = [
            {
                "profile": "bulk-reader",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "cache_hit": False,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 100,
            },
            {
                "profile": "bulk-reader",
                "model": "claude-haiku-4-5",
                "parent_model": "claude-opus-4.8",
                "cache_hit": True,
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 0,
                "worker_output_tokens": 0,
                "returned_summary_tokens": 100,
            },
        ]
        exit_code, output = self._run(events)
        self.assertEqual(exit_code, 0)
        self.assertIn("Net tokens saved vs direct: +1,300 (65.00%)", output)
        self.assertIn("includes 1 cache-hit record", output)
        self.assertIn("estimated worker tokens avoided by cache are shown separately", output)

    def test_run_report_output_file(self):
        events = [
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
            }
        ]
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text(
                json.dumps(events[0]) + "\n",
                encoding="utf-8",
            )
            output_file = Path(directory) / "report.json"
            exit_code = run_report([
                "--metrics-file", str(metrics_file),
                "--output-file", str(output_file),
                "--json",
            ])
            self.assertEqual(exit_code, 0)
            self.assertTrue(output_file.exists())
            report = json.loads(output_file.read_text(encoding="utf-8"))
            self.assertEqual(report["tokens"]["records"], 1)

    def test_run_report_group_by_day(self):
        now = dt.datetime.now(dt.timezone.utc)
        events = [
            {
                "estimated_source_tokens": 1000,
                "worker_input_tokens": 200,
                "worker_output_tokens": 50,
                "returned_summary_tokens": 100,
                "timestamp": now.isoformat(),
            },
            {
                "estimated_source_tokens": 2000,
                "worker_input_tokens": 400,
                "worker_output_tokens": 100,
                "returned_summary_tokens": 200,
                "timestamp": (now - dt.timedelta(days=1)).isoformat(),
            },
        ]
        exit_code, output = self._run(events, "--json", "--group-by", "day")
        self.assertEqual(exit_code, 0)
        report = json.loads(output)
        self.assertIn("trend", report)
        self.assertEqual(len(report["trend"]), 2)


if __name__ == "__main__":
    unittest.main()
