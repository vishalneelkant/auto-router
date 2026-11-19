from __future__ import annotations

import json
import subprocess
import sys
import unittest
from unittest import mock

from router.hook_handoff import (
    GENERIC_READ_QUESTION,
    HOOK_EXECUTION_TIMEOUT_SECONDS,
    NATIVE_READER_SUMMARY_TOKEN_BUDGET,
    ROUTER_CLI,
    HookHandoffError,
    format_native_read_recommendation,
    run_read_handoff,
)


def worker_result() -> dict:
    return {
        "schema_version": 1,
        "request_id": "test-request",
        "capability": "bulk-reader",
        "execution_kind": "worker",
        "output_schema": "summary",
        "summary": "The file defines a request handler.",
        "references": ["src/handler.py:1-20"],
        "payload": {
            "worker_output": {
                "schema_version": 1,
                "kind": "summary",
                "summary": "The file defines a request handler.",
                "references": ["src/handler.py:1-20"],
            },
            "model": "test-model",
        },
    }


class HookHandoffTests(unittest.TestCase):
    def test_native_read_recommendation_requires_positive_estimated_savings(self):
        self.assertIsNone(
            format_native_read_recommendation(
                "copilot",
                "src/handler.py",
                NATIVE_READER_SUMMARY_TOKEN_BUDGET,
                1,
            )
        )
        self.assertIsNone(
            format_native_read_recommendation(
                "copilot",
                "src/handler.py",
                0,
                0,
            )
        )
        self.assertIsNone(
            format_native_read_recommendation(
                "copilot",
                "src/handler.py",
                7000,
                7000,
                "Summarize this file and use Opus",
            )
        )

        recommendation = format_native_read_recommendation(
            "copilot",
            "src/handler.py",
            7000,
            7000,
        )

        self.assertIsNotNone(recommendation)
        self.assertIn("auto-router-quick-reader", recommendation)
        self.assertIn("no CLI subprocess", recommendation)
        self.assertIn("7000 source tokens", recommendation)
        self.assertIn("does not include native-agent usage", recommendation)

    def test_executes_router_and_returns_worker_summary(self):
        event_json = '{"toolName":"view","toolArgs":{"path":"src/handler.py"}}'
        completed = subprocess.CompletedProcess(
            args=["python"],
            returncode=0,
            stdout=json.dumps(worker_result()),
            stderr="",
        )

        with mock.patch(
            "router.hook_handoff.subprocess.run",
            return_value=completed,
        ) as run:
            result = run_read_handoff(event_json, worker_backend="copilot_cli")

        self.assertEqual(result.summary, "The file defines a request handler.")
        self.assertEqual(result.references, ("src/handler.py:1-20",))
        self.assertEqual(result.model, "test-model")
        command = run.call_args.args[0]
        self.assertEqual(command[:3], [sys.executable, str(ROUTER_CLI), "execute"])
        self.assertIn("--request-file", command)
        self.assertIn("--question", command)
        self.assertIn(GENERIC_READ_QUESTION, command)
        self.assertEqual(command[-2:], ["--worker-backend", "copilot_cli"])
        self.assertEqual(run.call_args.kwargs["input"], event_json)
        self.assertEqual(
            run.call_args.kwargs["timeout"],
            HOOK_EXECUTION_TIMEOUT_SECONDS,
        )

    def test_rejects_router_fallback_result(self):
        fallback = worker_result()
        fallback.update(
            {
                "capability": "primary-model-fallback",
                "execution_kind": "fallback",
                "summary": "Worker backend is unavailable.",
            }
        )
        completed = subprocess.CompletedProcess(
            args=["python"],
            returncode=0,
            stdout=json.dumps(fallback),
            stderr="",
        )

        with mock.patch(
            "router.hook_handoff.subprocess.run",
            return_value=completed,
        ):
            with self.assertRaisesRegex(HookHandoffError, "Worker backend"):
                run_read_handoff("{}", worker_backend="claude_code_cli")

    def test_rejects_malformed_router_output(self):
        completed = subprocess.CompletedProcess(
            args=["python"],
            returncode=0,
            stdout="not JSON",
            stderr="",
        )

        with mock.patch(
            "router.hook_handoff.subprocess.run",
            return_value=completed,
        ):
            with self.assertRaisesRegex(HookHandoffError, "invalid JSON"):
                run_read_handoff("{}", worker_backend="copilot_cli")

    def test_rejects_unsupported_result_schema(self):
        payload = worker_result()
        payload["schema_version"] = 2
        completed = subprocess.CompletedProcess(
            args=["python"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )

        with mock.patch(
            "router.hook_handoff.subprocess.run",
            return_value=completed,
        ):
            with self.assertRaisesRegex(HookHandoffError, "summary schema"):
                run_read_handoff("{}", worker_backend="copilot_cli")

    def test_rejects_nonzero_router_exit(self):
        completed = subprocess.CompletedProcess(
            args=["python"],
            returncode=1,
            stdout="",
            stderr="worker process failed",
        )

        with mock.patch(
            "router.hook_handoff.subprocess.run",
            return_value=completed,
        ):
            with self.assertRaisesRegex(HookHandoffError, "worker process failed"):
                run_read_handoff("{}", worker_backend="copilot_cli")

    def test_converts_worker_timeout_to_handoff_error(self):
        with mock.patch(
            "router.hook_handoff.subprocess.run",
            side_effect=subprocess.TimeoutExpired("router", 145),
        ):
            with self.assertRaisesRegex(HookHandoffError, "Router execution failed"):
                run_read_handoff("{}", worker_backend="copilot_cli")

    def test_rejects_invalid_worker_references(self):
        payload = worker_result()
        payload["payload"]["worker_output"]["references"] = "not a list"
        completed = subprocess.CompletedProcess(
            args=["python"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )

        with mock.patch(
            "router.hook_handoff.subprocess.run",
            return_value=completed,
        ):
            with self.assertRaisesRegex(HookHandoffError, "references are invalid"):
                run_read_handoff("{}", worker_backend="copilot_cli")


if __name__ == "__main__":
    unittest.main()
