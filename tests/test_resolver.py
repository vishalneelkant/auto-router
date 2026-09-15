import os
import sys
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
        self.assertEqual([entry["id"] for entry in models], ["fast", "fallback"])

    def test_environment_override_has_highest_priority(self):
        with mock.patch.dict(
            os.environ,
            {"COPILOT_ROUTER_BULK_READER_MODEL": "test-model"},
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

        self.assertIn("-s", command)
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
        self.assertEqual(captured["environment"]["COPILOT_ROUTER_NESTED"], "1")

    def test_retryable_failure_detection(self):
        self.assertTrue(resolver.is_retryable_failure("Copilot CLI timed out"))
        self.assertTrue(resolver.is_retryable_failure("service unavailable"))
        self.assertFalse(resolver.is_retryable_failure("unknown model"))

    def test_rejects_startup_text_as_worker_output(self):
        with self.assertRaisesRegex(RuntimeError, "startup text"):
            resolver.validate_worker_output(
                "Ready — environment summary\nProvide the operation to perform."
            )

    def test_rejects_oversized_prompt_before_subprocess(self):
        with self.assertRaisesRegex(RuntimeError, "exceeding"):
            resolver.call_model("test-model", "x" * resolver.MAX_PROMPT_CHARS, 100)

    def test_splits_large_message_into_questioned_chunks(self):
        chunks = resolver.split_message(
            "x" * (resolver.MAX_MESSAGE_CHARS + 1)
            + "\nQuestion: summarize this"
        )

        self.assertEqual(len(chunks), 2)
        self.assertTrue(all("Question: summarize this" in chunk for chunk in chunks))

    def test_unknown_profile_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Unknown worker profile"):
            resolver.resolve_models("unknown")


if __name__ == "__main__":
    unittest.main()
