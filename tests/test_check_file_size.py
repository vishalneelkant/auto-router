import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import check_file_size
from router.hook_handoff import HookHandoff, HookHandoffError


class CheckFileSizeTests(unittest.TestCase):
    def run_hook(self, event, nested=None):
        environment = mock.patch.dict(os.environ, {}, clear=True)
        if nested is not None:
            environment = mock.patch.dict(
                os.environ,
                {"AUTO_ROUTER_NESTED": nested},
                clear=True,
            )

        with environment, mock.patch.object(
            sys,
            "stdin",
            io.StringIO(json.dumps(event)),
        ), mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            exit_code = check_file_size.main()

        return exit_code, json.loads(output.getvalue())

    def test_allows_small_file(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("line\n" * 350)
            path = file.name

        try:
            _, result = self.run_hook(
                {"toolName": "view", "toolArgs": {"path": path}}
            )
            self.assertEqual(result["permissionDecision"], "allow")
        finally:
            Path(path).unlink()

    def test_denies_large_full_file_read(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            with mock.patch.object(
                check_file_size,
                "run_read_handoff",
                return_value=HookHandoff(
                    summary="The file defines the request handler.",
                    references=(f"{path}:1-20",),
                    model="test-model",
                ),
            ) as handoff:
                _, result = self.run_hook(
                    {"toolName": "view", "toolArgs": {"path": path}}
                )
            self.assertEqual(result["permissionDecision"], "deny")
            self.assertIn(
                "The file defines the request handler.",
                result["permissionDecisionReason"],
            )
            self.assertIn(f"{path}:1-20", result["permissionDecisionReason"])
            handoff.assert_called_once()
            self.assertEqual(
                handoff.call_args.kwargs["worker_backend"],
                "copilot_cli",
            )
        finally:
            Path(path).unlink()

    def test_allows_large_file_when_worker_fails(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            with mock.patch.object(
                check_file_size,
                "run_read_handoff",
                side_effect=HookHandoffError("worker unavailable"),
            ), mock.patch("sys.stderr", new_callable=io.StringIO) as error_output:
                _, result = self.run_hook(
                    {"toolName": "view", "toolArgs": {"path": path}}
                )
            self.assertEqual(result["permissionDecision"], "allow")
            self.assertIn("worker unavailable", error_output.getvalue())
        finally:
            Path(path).unlink()

    def test_routes_vscode_read_file_tool_with_file_path(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            for tool_name in ("read_file", "readFile"):
                with self.subTest(tool_name=tool_name), mock.patch.object(
                    check_file_size,
                    "run_read_handoff",
                    return_value=HookHandoff(
                        summary="Handler outline.", references=(), model=None
                    ),
                ):
                    _, result = self.run_hook(
                        {"toolName": tool_name, "toolArgs": {"filePath": path}}
                    )
                self.assertEqual(result["permissionDecision"], "deny")
        finally:
            Path(path).unlink()

    def test_allows_vscode_read_file_with_line_range(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            _, result = self.run_hook(
                {
                    "toolName": "read_file",
                    "toolArgs": {"filePath": path, "startLine": 1, "endLine": 50},
                }
            )
            self.assertEqual(result["permissionDecision"], "allow")
        finally:
            Path(path).unlink()

    def test_allows_targeted_large_file_read(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            _, result = self.run_hook(
                {
                    "toolName": "view",
                    "toolArgs": {"path": path, "start_line": 1, "end_line": 10},
                }
            )
            self.assertEqual(result["permissionDecision"], "allow")
        finally:
            Path(path).unlink()

    def test_allows_view_range_large_file_read(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            _, result = self.run_hook(
                {
                    "toolName": "view",
                    "toolArgs": {"path": path, "view_range": [1, 10]},
                }
            )
            self.assertEqual(result["permissionDecision"], "allow")
        finally:
            Path(path).unlink()

    def test_allows_serialized_view_range_large_file_read(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as file:
            file.write("x='123456789'\n" * 351)
            path = file.name

        try:
            _, result = self.run_hook(
                {
                    "toolName": "view",
                    "toolArgs": {"path": path, "viewRange": "[1,10]"},
                }
            )
            self.assertEqual(result["permissionDecision"], "allow")
        finally:
            Path(path).unlink()

    def test_hook_failure_allows_read(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            check_file_size,
            "read_hook_input",
            side_effect=RuntimeError("hook failure"),
        ), mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            exit_code = check_file_size.main()

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            json.loads(output.getvalue()),
            {"permissionDecision": "allow"},
        )

    def test_allows_nested_camel_case_range(self):
        self.assertTrue(
            check_file_size.is_targeted_read(
                {"viewRange": {"startLine": 1, "endLine": 10}}
            )
        )

    def test_allows_deeply_nested_runtime_range(self):
        self.assertTrue(
            check_file_size.is_targeted_read(
                {
                    "input": {
                        "options": {
                            "viewRange": {
                                "startLine": 1,
                                "endLine": 10,
                            }
                        }
                    }
                }
            )
        )
        self.assertTrue(
            check_file_size.is_targeted_read(
                {"range": {"lineStart": 1, "lineEnd": 10}}
            )
        )

    def test_nested_worker_is_allowed(self):
        _, result = self.run_hook({}, nested="1")
        self.assertEqual(result["permissionDecision"], "allow")

    def test_non_view_tool_is_allowed(self):
        _, result = self.run_hook({"toolName": "edit", "toolArgs": {}})
        self.assertEqual(result["permissionDecision"], "allow")


if __name__ == "__main__":
    unittest.main()
