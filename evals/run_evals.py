#!/usr/bin/env python3

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock


EVALS_DIR = Path(__file__).resolve().parent
ROUTER_ROOT = EVALS_DIR.parent
sys.path.insert(0, str(ROUTER_ROOT))
sys.path.insert(0, str(ROUTER_ROOT / "scripts"))

import check_file_size
import router_gain
from router.contracts import (
    ExecutionKind,
    Operation,
    Risk,
    RouteRequest,
    RoutingContext,
)
from router.dispatcher import RouterDispatcher
from router.policy import DeterministicPolicyRouter
from router.registry import CapabilityRegistry
from router.cache import RouterCache
from router.selection import (
    auto_selection_enabled,
    format_profile_hint,
    profile_for,
    recommend_profile,
)
from router.selection_hook import process_prompt_event


SCHEMA_VERSION = 1


def load_cases() -> dict[str, Any]:
    return json.loads((EVALS_DIR / "eval_cases.json").read_text(encoding="utf-8"))


def make_fixture(path: Path, lines: int) -> None:
    path.write_text(
        "".join(
            f"line {index} = '1234567890'\n"
            for index in range(1, lines + 1)
        ),
        encoding="utf-8",
    )


def run_hook_case(case: dict[str, Any], fixture: Path) -> tuple[bool, str]:
    tool_args = dict(case["tool_args"])
    tool_args.setdefault("path", str(fixture))
    event = {
        "toolName": case["tool_name"],
        "toolArgs": tool_args,
    }
    environment = {"AUTO_ROUTER_NESTED": "1"} if case.get("nested_worker") else {}
    output = io.StringIO()
    handoff_result = mock.Mock(
        summary="Auto Router evaluation summary.",
        references=("fixture.py:1-12",),
        model="eval-fake-model",
    )
    with mock.patch.dict(
        os.environ,
        environment,
        clear=not environment,
    ), mock.patch.object(
        sys,
        "stdin",
        io.StringIO(json.dumps(event)),
    ), mock.patch.object(
        check_file_size,
        "run_read_handoff",
        return_value=handoff_result,
    ), redirect_stdout(output):
        check_file_size.main()

    result = json.loads(output.getvalue())
    actual = result["permissionDecision"]
    expected = case["expected_decision"]
    return actual == expected, f"expected={expected}, actual={actual}"


def build_request(case: dict[str, Any], root: Path) -> RouteRequest:
    references = ("fixture.py:1-12",) if case.get("reference_count") else ()
    context = RoutingContext(
        repository="eval-repository",
        cwd=str(root),
        branch="main",
        file_count=case["file_count"],
        line_count=case["line_count"],
        token_count=case["token_count"],
        total_bytes=case["token_count"] * 4,
        estimated_context_tokens=case["token_count"],
        context_usage_percent=case["token_count"] / 80,
        independent_task_count=0,
        has_reference_pattern=bool(references),
        contains_binary=False,
        contains_sensitive_paths=False,
        explicit_context_usage=False,
        reference_count=len(references),
        has_uncommitted_changes=False,
        has_untracked_files=False,
    )
    return RouteRequest(
        schema_version=SCHEMA_VERSION,
        request_id=f"eval-{case['name']}",
        operation=Operation(case["operation"]),
        risk=Risk(case["risk"]),
        context=context,
        references=references,
        intent=case["intent"],
        expected_output="summary",
        payload={"paths": [str(root / "fixture.py")]},
    )


def run_routing_case(case: dict[str, Any], root: Path) -> tuple[bool, str]:
    request = build_request(case, root)
    decision = DeterministicPolicyRouter(CapabilityRegistry.from_default()).route(request)
    actual = (decision.capability.name, decision.execution_kind.value)
    expected = (case["expected_capability"], case["expected_execution_kind"])
    if actual != expected:
        return False, f"expected={expected}, actual={actual}"

    expected_fallback_reason = case.get("expected_fallback_reason")
    if expected_fallback_reason:
        dispatcher = RouterDispatcher(
            worker_executor=mock.Mock(),
            subprocess_runner=mock.Mock(),
            telemetry_destination=root / "routing-telemetry.jsonl",
        )
        result = dispatcher.execute(request)
        fallback = result.payload.get("fallback", {})
        expected_paths = request.payload.get("paths", [])
        fallback_ok = (
            result.payload.get("tool_family") == "code-review-graph"
            and bool(result.payload.get("suggested_operations"))
            and len(result.payload["suggested_operations"])
            == case.get("expected_graph_operations")
            and fallback.get("execution_kind") == "fallback"
            and fallback.get("capability") == "primary-model-fallback"
            and fallback.get("reason_code") == expected_fallback_reason
            and fallback.get("query") == case["intent"]
            and fallback.get("paths") == expected_paths
        )
        return (
            fallback_ok,
            f"route={actual}, fallback_reason={fallback.get('reason_code')}",
        )

    return True, f"expected={expected}, actual={actual}"


def run_selection_case(case: dict[str, Any]) -> tuple[bool, str]:
    enabled = auto_selection_enabled(
        "false" if case.get("enabled") is False else "true"
    )
    recommendation = recommend_profile(case["prompt"]) if enabled else None
    actual_tier = recommendation.tier if recommendation else None
    expected_tier = case["expected_tier"]
    if actual_tier != expected_tier:
        return (
            False,
            f"expected_tier={expected_tier}, actual_tier={actual_tier}",
        )

    hook_result = process_prompt_event(
        case["host"], {"prompt": case["prompt"]}, enabled=enabled
    )
    if expected_tier is None:
        passed = hook_result == {}
        return passed, f"expected_no_guidance=True, actual={hook_result!r}"

    assert recommendation is not None
    profile = profile_for(case["host"], recommendation.tier)
    mapping_ok = (
        recommendation.profile_id == case["expected_profile"]
        and profile.profile_id == case["expected_profile"]
        and profile.model == case["expected_model"]
        and profile.effort == case["expected_effort"]
    )
    if case["host"] == "claude":
        hint_ok = (
            hook_result.get("hookSpecificOutput", {})
            .get("additionalContext", "")
            .find(profile.agent_name)
            >= 0
        )
    else:
        transformed = hook_result.get("modifiedTransformedPrompt", "")
        hint_ok = transformed.startswith(case["prompt"]) and profile.agent_name in transformed
    return (
        mapping_ok and hint_ok,
        f"tier={actual_tier}, agent={profile.agent_name}, model={profile.model}, "
        f"effort={profile.effort}, reason={recommendation.reason}, native_hint={hint_ok}",
    )


def run_selection_cost_matrix(matrix: dict[str, Any]) -> list[dict[str, Any]]:
    pricing = router_gain.load_pricing(ROUTER_ROOT / "config" / "model_pricing.yaml")
    baseline_model = matrix["baseline_model"]
    baseline_rates = pricing.models.get(baseline_model)
    if baseline_rates is None:
        raise ValueError(f"Selection cost baseline is not priced: {baseline_model}.")

    results = []
    priced_events = []
    overhead_credits = 0.0
    estimated_hint_tokens = 0
    unpriced_results = []
    for case in matrix["cases"]:
        recommendation = recommend_profile(case["prompt"])
        if recommendation is None or recommendation.tier != case["tier"]:
            results.append(
                {
                    "name": f"selection-cost/{case['name']}",
                    "passed": False,
                    "details": "prompt did not produce its expected tier",
                }
            )
            continue

        profile = profile_for(case["host"], recommendation.tier)
        model_name = pricing.aliases.get(profile.model, profile.model)
        if model_name not in pricing.models:
            passed = (
                case.get("expect_unpriced") is True
                and profile.model == case.get("expected_unpriced_model")
            )
            unpriced_results.append(
                {
                    "name": f"selection-cost/{case['name']}",
                    "passed": passed,
                    "details": (
                        f"model={profile.model}, no checked-in price; "
                        "credit savings are not claimed"
                    ),
                }
            )
            continue
        if case.get("expect_unpriced"):
            results.append(
                {
                    "name": f"selection-cost/{case['name']}",
                    "passed": False,
                    "details": f"expected an unpriced model, found rate for {model_name}",
                }
            )
            continue

        hint = format_profile_hint(case["host"], recommendation)
        hint_tokens = max(1, (len(hint) + 3) // 4)
        estimated_hint_tokens += hint_tokens
        event = {
            "profile": profile.profile_id,
            "model": model_name,
            "parent_model": baseline_model,
            "estimated_source_tokens": case["source_tokens"],
            "worker_input_tokens": case["worker_input_tokens"],
            "worker_output_tokens": case["worker_output_tokens"],
            "returned_summary_tokens": case["returned_summary_tokens"],
        }
        report = router_gain.build_report(
            [event],
            source_file=EVALS_DIR / "eval_cases.json",
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
        )
        credits = report["credits"]
        tokens = report["tokens"]
        hint_cost = hint_tokens * baseline_rates.input / 1_000_000
        routed_with_hint = credits["routed_credits"] + hint_cost
        saved_credits = credits["direct_credits"] - routed_with_hint
        savings_percent = (
            saved_credits / credits["direct_credits"] * 100
            if credits["direct_credits"]
            else None
        )
        net_tokens_saved = tokens["net_tokens_saved"] - hint_tokens
        minimum_savings = float(matrix["minimum_savings_percent"])
        passed = (
            credits["records"] == 1
            and savings_percent is not None
            and savings_percent >= minimum_savings
            and net_tokens_saved > 0
        )
        priced_events.append(event)
        overhead_credits += hint_cost
        results.append(
            {
                "name": f"selection-cost/{case['name']}",
                "passed": passed,
                "details": (
                    f"model={profile.model}, hint_tokens={hint_tokens}, "
                    f"saved_credits={saved_credits:.4f}, "
                    f"saved_percent={savings_percent:.2f}%, "
                    f"net_tokens_saved={net_tokens_saved:.0f}"
                ),
            }
        )

    if priced_events:
        aggregate = router_gain.build_report(
            priced_events,
            source_file=EVALS_DIR / "eval_cases.json",
            read_result=router_gain.ReadResult(priced_events, len(priced_events), 0),
            pricing=pricing,
        )
        credits = aggregate["credits"]
        tokens = aggregate["tokens"]
        routed_with_hint = credits["routed_credits"] + overhead_credits
        saved_credits = credits["direct_credits"] - routed_with_hint
        savings_percent = (
            saved_credits / credits["direct_credits"] * 100
            if credits["direct_credits"]
            else None
        )
        net_tokens_saved = tokens["net_tokens_saved"] - estimated_hint_tokens
        aggregate_passed = (
            credits["records"] == len(priced_events)
            and savings_percent is not None
            and savings_percent >= float(matrix["minimum_savings_percent"])
            and net_tokens_saved > 0
        )
        results.append(
            {
                "name": "selection-cost/aggregate",
                "passed": aggregate_passed,
                "details": (
                    f"baseline={baseline_model}, cases={len(priced_events)}, "
                    f"hint_tokens={estimated_hint_tokens}, "
                    f"saved_credits={saved_credits:.4f}, "
                    f"saved_percent={savings_percent:.2f}%, "
                    f"net_tokens_saved={net_tokens_saved:.0f}"
                ),
            }
        )
    results.extend(unpriced_results)
    return results


def fake_worker_executor(_request: RouteRequest, _decision: Any, _prompt: str, _timeout: int) -> tuple[str, str]:
    return (
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "kind": "summary",
                "summary": "The fixture contains three exported classes: Alpha, Beta, and Gamma.",
                "references": ["fixture.py:1-12"],
            }
        ),
        "eval-fake-model",
    )


def run_worker_benchmark(case: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    fixture = root / "fixture.py"
    fixture.write_text(
        "class Alpha:\n    pass\n\nclass Beta:\n    pass\n\nclass Gamma:\n    pass\n"
        + "".join(f"def helper_{index}():\n    return {index}\n\n" for index in range(1, 180)),
        encoding="utf-8",
    )
    request = build_request(
        {
            "name": "benchmark-large-read",
            "operation": "read",
            "risk": "low",
            "intent": "Summarize this large source file",
            "file_count": 3,
            "line_count": 351,
            "token_count": 9000,
        },
        root,
    )
    with tempfile.TemporaryDirectory() as cache_directory:
        cache = RouterCache(cache_directory, ttl_seconds=300, max_total_bytes=100000)
        dispatcher = RouterDispatcher(
            cache=cache,
            worker_executor=fake_worker_executor,
            telemetry_destination=Path(cache_directory) / "telemetry.jsonl",
        )
        with mock.patch.dict(
            os.environ,
            {
                "AUTO_ROUTER_METRICS_FILE": str(
                    Path(cache_directory) / "metrics.jsonl"
                )
            },
            clear=False,
        ):
            started = time.perf_counter()
            first = dispatcher.execute(request)
            first_latency_ms = (time.perf_counter() - started) * 1000
            started = time.perf_counter()
            second = dispatcher.execute(request)
            second_latency_ms = (time.perf_counter() - started) * 1000

    worker_output = first.payload["worker_output"]
    source_tokens = max(1, len(fixture.read_text(encoding="utf-8")) // 4)
    summary_tokens = max(1, len(worker_output["summary"]) // 4)
    quality_ok = all(
        fact.lower() in worker_output["summary"].lower()
        for fact in case["expected_facts"]
    ) and all(
        reference in worker_output["references"]
        for reference in case["expected_references"]
    )
    cache_ok = bool(first.payload["cache_hit"] is False and second.payload["cache_hit"] is True)
    return [
        {
            "name": "worker-golden-quality",
            "passed": quality_ok,
            "details": f"facts_and_references={quality_ok}",
        },
        {
            "name": "worker-cache-hit",
            "passed": cache_ok,
            "details": f"first_hit={first.payload['cache_hit']}, second_hit={second.payload['cache_hit']}",
        },
        {
            "name": "worker-result-kind",
            "passed": first.execution_kind is ExecutionKind.WORKER,
            "details": f"execution_kind={first.execution_kind.value}",
        },
        {
            "name": "primary-context-reduction",
            "passed": summary_tokens < source_tokens,
            "details": f"source_tokens={source_tokens}, summary_tokens={summary_tokens}, context_avoided={source_tokens - summary_tokens}",
        },
        {
            "name": "worker-latency-measured",
            "passed": first_latency_ms >= 0 and second_latency_ms >= 0,
            "details": f"first_ms={first_latency_ms:.2f}, second_ms={second_latency_ms:.2f}",
        },
    ]


def run_cost_savings_matrix(matrix: dict[str, Any]) -> list[dict[str, Any]]:
    pricing = router_gain.load_pricing(ROUTER_ROOT / "config" / "model_pricing.yaml")
    worker_model = matrix["worker_model"]
    parent_model = matrix["parent_model"]
    minimum_savings_percent = float(matrix["minimum_savings_percent"])
    events = []
    results = []

    for case in matrix["cases"]:
        event = {
            "profile": case["profile"],
            "model": worker_model,
            "parent_model": parent_model,
            "estimated_source_tokens": case["source_tokens"],
            "worker_input_tokens": case["worker_input_tokens"],
            "worker_output_tokens": case["worker_output_tokens"],
            "returned_summary_tokens": case["returned_summary_tokens"],
        }
        events.append(event)
        report = router_gain.build_report(
            [event],
            source_file=EVALS_DIR / "eval_cases.json",
            read_result=router_gain.ReadResult([event], 1, 0),
            pricing=pricing,
        )
        credits = report["credits"]
        tokens = report["tokens"]
        savings_percent = credits["savings_percent"]
        passed = (
            credits["records"] == 1
            and savings_percent is not None
            and savings_percent >= minimum_savings_percent
            and tokens["net_tokens_saved"] is not None
            and tokens["net_tokens_saved"] < 0
        )
        results.append(
            {
                "name": f"credit-savings/{case['name']}",
                "passed": passed,
                "details": (
                    f"direct={credits['direct_credits']:.4f}, "
                    f"routed={credits['routed_credits']:.4f}, "
                    f"saved={credits['credits_saved']:.4f}, "
                    f"saved_percent={savings_percent:.2f}%, "
                    f"net_token_change={-tokens['net_tokens_saved']:+.0f}"
                ),
            }
        )

    aggregate = router_gain.build_report(
        events,
        source_file=EVALS_DIR / "eval_cases.json",
        read_result=router_gain.ReadResult(events, len(events), 0),
        pricing=pricing,
    )
    aggregate_credits = aggregate["credits"]
    aggregate_tokens = aggregate["tokens"]
    aggregate_savings_percent = aggregate_credits["savings_percent"]
    aggregate_passed = (
        aggregate_credits["records"] == len(events)
        and aggregate_savings_percent is not None
        and aggregate_savings_percent >= minimum_savings_percent
        and aggregate_tokens["net_tokens_saved"] is not None
        and aggregate_tokens["net_tokens_saved"] < 0
    )
    results.append(
        {
            "name": "credit-savings/aggregate",
            "passed": aggregate_passed,
            "details": (
                f"worker={worker_model}, parent={parent_model}, "
                f"direct={aggregate_credits['direct_credits']:.4f}, "
                f"routed={aggregate_credits['routed_credits']:.4f}, "
                f"saved={aggregate_credits['credits_saved']:.4f}, "
                f"saved_percent={aggregate_savings_percent:.2f}%, "
                f"net_token_change={-aggregate_tokens['net_tokens_saved']:+.0f}"
            ),
        }
    )
    return results


def run(verbosity: int) -> int:
    cases = load_cases()
    passed = 0
    failed = 0

    def report(name: str, success: bool, details: str) -> None:
        nonlocal passed, failed
        if success:
            passed += 1
            marker = "PASS"
        else:
            failed += 1
            marker = "FAIL"
        if verbosity:
            print(f"{marker:4} {name}: {details}")

    with tempfile.TemporaryDirectory(prefix="auto-router-evals-") as directory:
        root = Path(directory)
        for index, case in enumerate(cases["hook_cases"], start=1):
            fixture = root / f"hook-{index}.txt"
            make_fixture(fixture, case["lines"])
            success, details = run_hook_case(case, fixture)
            report(f"hook/{case['name']}", success, details)

        fixture = root / "fixture.py"
        fixture.write_text("class Alpha:\n    pass\n", encoding="utf-8")
        for case in cases["routing_cases"]:
            success, details = run_routing_case(case, root)
            report(f"routing/{case['name']}", success, details)

        for case in cases["selection_cases"]:
            success, details = run_selection_case(case)
            report(f"selection/{case['name']}", success, details)

        for result in run_worker_benchmark(cases["worker_case"], root):
            report(f"benchmark/{result['name']}", result["passed"], result["details"])

        for result in run_cost_savings_matrix(cases["cost_savings_matrix"]):
            report(f"matrix/{result['name']}", result["passed"], result["details"])

        for result in run_selection_cost_matrix(cases["selection_cost_matrix"]):
            report(f"selection-matrix/{result['name']}", result["passed"], result["details"])

    print(f"Evaluation summary: {passed} passed, {failed} failed, {passed + failed} total")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run offline Auto Router evaluations.")
    parser.add_argument("-q", "--quiet", action="store_true", help="Print only the final summary.")
    args = parser.parse_args()
    return run(verbosity=0 if args.quiet else 1)


if __name__ == "__main__":
    raise SystemExit(main())
