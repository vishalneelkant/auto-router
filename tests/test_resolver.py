import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

WORKERS_DIR = Path(__file__).resolve().parents[1] / "workers"
sys.path.insert(0, str(WORKERS_DIR))

import resolver


class ResolverTests(unittest.TestCase):
    def test_resolves_models_by_priority(self):
        profile, models = resolver.resolve_models("bulk-reader")

        self.assertEqual(profile["max_output_tokens"], 5000)
        self.assertEqual(
            [entry["id"] for entry in models],
            ["speed", "standard", "quality-fallback"],
        )

    def test_resolves_only_models_for_claude_backend(self):
        _, models = resolver.resolve_models(
            "bulk-reader",
            backend="claude_code_cli",
        )

        self.assertEqual(
            [(entry["id"], entry["model"], entry["backend"]) for entry in models],
            [("claude-code", "haiku", "claude_code_cli")],
        )

    def test_rejects_unknown_worker_backend(self):
        with self.assertRaisesRegex(RuntimeError, "Unsupported worker backend"):
            resolver.resolve_models("bulk-reader", backend="unknown")

    def test_environment_override_has_highest_priority(self):
        with mock.patch.dict(
            os.environ,
            {"AUTO_ROUTER_BULK_READER_MODEL": "test-model"},
            clear=False,
        ):
            _, models = resolver.resolve_models("bulk-reader")

        self.assertEqual(models[0]["id"], "environment")
        self.assertEqual(models[0]["model"], "test-model")

    def test_builds_authenticated_copilot_command(self):
        with mock.patch.object(
            resolver,
            "resolve_copilot_launcher",
            return_value=["copilot"],
        ):
            command = resolver.build_copilot_command("test-model", "test prompt")

        self.assertNotIn("-s", command)
        self.assertIn("--no-ask-user", command)
        self.assertIn("--disable-builtin-mcps", command)
        self.assertIn("--available-tools=", command)
        self.assertNotIn("--allow-all-tools", command)
        self.assertIn("--model", command)
        self.assertEqual(command[command.index("--model") + 1], "test-model")
        self.assertEqual(command[command.index("-p") + 1], "test prompt")

    def test_call_model_sets_nested_environment(self):
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            captured["environment"] = kwargs["env"]
            return SimpleNamespace(returncode=0, stdout="response", stderr="")

        with mock.patch.object(
            resolver,
            "resolve_copilot_launcher",
            return_value=["copilot"],
        ), mock.patch.object(
            resolver.subprocess,
            "run",
            side_effect=fake_run,
        ):
            result = resolver.call_model("test-model", "message", 100)

        self.assertEqual(result, "response")
        self.assertEqual(captured["environment"]["AUTO_ROUTER_NESTED"], "1")

    def test_retryable_failure_detection(self):
        self.assertTrue(resolver.is_retryable_failure("Copilot CLI timed out"))
        self.assertTrue(resolver.is_retryable_failure("service unavailable"))
        self.assertFalse(resolver.is_retryable_failure("unknown model"))

    def test_rejects_startup_text_as_worker_output(self):
        with self.assertRaisesRegex(RuntimeError, "startup text"):
            resolver.validate_worker_output(
                "Ready — environment summary\nProvide the operation to perform."
            )

    def test_rejects_echoed_worker_instructions_as_output(self):
        with self.assertRaisesRegex(RuntimeError, "echoed Auto Router worker instructions"):
            resolver.validate_worker_output(
                "You are a stateless worker model for Auto Router. "
                "Do not inspect the environment or call tools."
            )

    def test_rejects_oversized_prompt_before_subprocess(self):
        with self.assertRaisesRegex(RuntimeError, "exceeding"):
            resolver.call_model("test-model", "x" * resolver.MAX_PROMPT_CHARS, 100)

    def test_splits_large_message_into_questioned_chunks(self):
        lines = "\n".join(f"line {index} " + "x" * 60 for index in range(1000))
        chunks = resolver.split_message(lines + "\nQuestion: summarize this")

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all("Question: summarize this" in chunk for chunk in chunks))
        self.assertTrue(
            all(resolver.command_length(chunk) <= resolver.MAX_PROMPT_CHARS for chunk in chunks)
        )

    def test_main_records_explicit_token_flow_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            input_file = Path(directory) / "request.txt"
            metrics_file = Path(directory) / "metrics.jsonl"
            input_file.write_text("x" * 400, encoding="utf-8")
            arguments = [
                "resolver.py",
                "--profile",
                "bulk-reader",
                "--input-file",
                str(input_file),
            ]
            with mock.patch.object(sys, "argv", arguments), mock.patch.object(
                resolver,
                "resolve_models",
                return_value=(
                    {"max_output_tokens": 100},
                    [{"id": "fast", "model": "test-model", "priority": 1}],
                ),
            ), mock.patch.object(
                resolver,
                "call_model",
                return_value="short summary",
            ), mock.patch.dict(
                os.environ,
                {resolver.METRICS_ENV: str(metrics_file)},
                clear=False,
            ):
                exit_code = resolver.main()

            event = json.loads(metrics_file.read_text(encoding="utf-8"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            event["returned_summary_tokens"],
            resolver.approximate_tokens("short summary"),
        )
        self.assertEqual(
            event["estimated_total_token_change"],
            -event["estimated_net_tokens_saved"],
        )
        self.assertEqual(
            event["estimated_end_to_end_tokens"],
            event["worker_input_tokens"]
            + event["worker_output_tokens"]
            + event["returned_summary_tokens"],
        )

    def test_unknown_profile_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Unknown worker profile"):
            resolver.resolve_models("unknown")


if __name__ == "__main__":
    unittest.main()
