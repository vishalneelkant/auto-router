from __future__ import annotations

import io
import json
import os
import sys
import uuid
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import check_file_size_claude
from router.hook_handoff import HookHandoff, HookHandoffError


class CheckFileSizeClaudeTests(unittest.TestCase):
    def run_hook(self, event=None, *, raw_input=None, environment=None):
        raw = raw_input if raw_input is not None else json.dumps(event)
        env = mock.patch.dict(os.environ, environment or {}, clear=True)
        with env, mock.patch.object(sys, "stdin", io.StringIO(raw)), mock.patch(
            "sys.stdout", new_callable=io.StringIO
        ) as output:
            exit_code = check_file_size_claude.main()
        response = output.getvalue()
        return exit_code, json.loads(response) if response.strip() else None

    def make_file(self, line_count):
        path = (
            Path(__file__).resolve().parent
            / f".check_file_size_claude_{uuid.uuid4().hex}.txt"
        )
        path.write_text("line\n" * line_count, encoding="utf-8")
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        return path

    def assert_response(self, result, decision, reason=None):
        self.assertEqual(set(result), {"hookSpecificOutput"})
        hook_output = result["hookSpecificOutput"]
        expected = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
        }
        if reason is not None:
            expected["permissionDecisionReason"] = reason
        self.assertEqual(hook_output, expected)

    def test_allows_non_read_calls(self):
        exit_code, result = self.run_hook({"tool_name": "Bash"})
        self.assertEqual(exit_code, 0)
        self.assertIsNone(result)

    def test_allows_small_full_file_read(self):
        path = self.make_file(100)
        exit_code, result = self.run_hook(
            {"tool_name": "Read", "tool_input": {"file_path": str(path)}}
        )
        self.assertEqual(exit_code, 0)
        self.assertIsNone(result)

    def test_denies_large_full_file_read_with_claude_schema(self):
        path = self.make_file(351)
        with mock.patch.object(
            check_file_size_claude,
            "run_read_handoff",
            return_value=HookHandoff(
                summary="The file contains the session entry point.",
                references=(f"{path}:1-15",),
                model="test-model",
            ),
        ) as handoff:
            exit_code, result = self.run_hook(
                {"tool_name": "Read", "tool_input": {"file_path": str(path)}}
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(set(result), {"hookSpecificOutput"})
        hook_output = result["hookSpecificOutput"]
        self.assertEqual(
            set(hook_output),
            {
                "hookEventName",
                "permissionDecision",
                "permissionDecisionReason",
            },
        )
        self.assertEqual(hook_output["hookEventName"], "PreToolUse")
        self.assertEqual(hook_output["permissionDecision"], "deny")
        self.assertIn(
            "The file contains the session entry point.",
            hook_output["permissionDecisionReason"],
        )
        self.assertIn(f"{path}:1-15", hook_output["permissionDecisionReason"])
        self.assertIn("targeted line reads", hook_output["permissionDecisionReason"])
        handoff.assert_called_once()
        self.assertEqual(
            handoff.call_args.kwargs["worker_backend"],
            "claude_code_cli",
        )

    def test_allows_large_file_when_worker_fails(self):
        path = self.make_file(351)
        with mock.patch.object(
            check_file_size_claude,
            "run_read_handoff",
            side_effect=HookHandoffError("worker unavailable"),
        ), mock.patch("sys.stderr", new_callable=io.StringIO) as error_output:
            exit_code, result = self.run_hook(
                {"tool_name": "Read", "tool_input": {"file_path": str(path)}}
            )
        self.assertEqual(exit_code, 0)
        self.assertIsNone(result)
        self.assertIn("worker unavailable", error_output.getvalue())

    def test_allows_bounded_reads_of_large_files(self):
        path = self.make_file(500)
        for bounds in (
            {"offset": 20, "limit": 10},
            {"offset": 20},
            {"limit": 10},
        ):
            with self.subTest(bounds=bounds):
                exit_code, result = self.run_hook(
                    {
                        "tool_name": "Read",
                        "tool_input": {"file_path": str(path), **bounds},
                    }
                )
                self.assertEqual(exit_code, 0)
                self.assertIsNone(result)

    def test_allows_missing_file_for_claude_to_report(self):
        missing_path = Path(__file__).resolve().parent / (
            f"missing_{uuid.uuid4().hex}.txt"
        )
        exit_code, result = self.run_hook(
            {"tool_name": "Read", "tool_input": {"file_path": str(missing_path)}}
        )
        self.assertEqual(exit_code, 0)
        self.assertIsNone(result)

    def test_nested_worker_bypasses_hook_input(self):
        exit_code, result = self.run_hook(
            raw_input="not JSON",
            environment={"AUTO_ROUTER_NESTED": "1"},
        )
        self.assertEqual(exit_code, 0)
        self.assertIsNone(result)

    def test_malformed_event_fails_closed_with_claude_schema(self):
        exit_code, result = self.run_hook(raw_input="not JSON")
        self.assertEqual(exit_code, 0)
        self.assertEqual(set(result), {"hookSpecificOutput"})
        hook_output = result["hookSpecificOutput"]
        self.assertEqual(
            set(hook_output),
            {
                "hookEventName",
                "permissionDecision",
                "permissionDecisionReason",
            },
        )
        self.assertEqual(hook_output["hookEventName"], "PreToolUse")
        self.assertEqual(hook_output["permissionDecision"], "deny")
        self.assertIn("could not evaluate", hook_output["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
