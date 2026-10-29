import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml


ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.selection import (
    auto_selection_enabled,
    profile_for,
    recommend_profile,
    selection_enabled_from_environment,
)
from router.selection_hook import process_prompt_event


class ProfileSelectionTests(unittest.TestCase):
    def test_writer_recommendation_is_opt_in_and_generation_only(self):
        prompt = "Generate repetitive boilerplate matching the reference style"
        with mock.patch.dict(
            os.environ, {"AUTO_ROUTER_WRITER_SELECTION_ENABLED": "false"}
        ):
            self.assertEqual(recommend_profile(prompt).profile_id, "standard-worker")
        with mock.patch.dict(
            os.environ, {"AUTO_ROUTER_WRITER_SELECTION_ENABLED": "true"}
        ):
            self.assertEqual(recommend_profile(prompt).profile_id, "bulk-writer")
            for excluded in (
                "Explain how to generate repetitive boilerplate",
                "Review this template and write a summary",
                "Generate repetitive authentication boilerplate",
                "Generate repetitive database migration code",
                "Generate repetitive boilerplate for a system-wide concurrency redesign across the repository",
                "Run the tests for generated boilerplate",
                "Generate repetitive boilerplate and use Haiku",
            ):
                with self.subTest(prompt=excluded):
                    recommendation = recommend_profile(excluded)
                    self.assertNotEqual(
                        getattr(recommendation, "profile_id", None), "bulk-writer"
                    )

    def test_selects_quick_standard_and_deep_profiles(self):
        cases = (
            ("Summarize the route behavior in router/policy.py", "quick"),
            ("Add a unit test for the compatibility helper", "standard"),
            ("Analyze architecture trade-offs across multiple modules", "deep"),
        )
        for prompt, expected_tier in cases:
            with self.subTest(prompt=prompt):
                recommendation = recommend_profile(prompt)
                self.assertIsNotNone(recommendation)
                self.assertEqual(recommendation.tier, expected_tier)

    def test_matches_human_judgement_on_uat_prompt_matrix(self):
        matrix = (
            ("Summarize the route behavior in router/policy.py", "quick"),
            ("What does dispatcher.py do?", "quick"),
            ("How is caching implemented here?", "quick"),
            ("Where is the retry logic defined?", "quick"),
            ("Explain the request lifecycle", "quick"),
            ("List the public functions in cache.py", "quick"),
            ("Find the worker backend in the transformed request", "quick"),
            ("Add a unit test for the compatibility helper", "standard"),
            ("Rename the variable foo to bar in utils.py", "standard"),
            ("Fix the typo in the README", "standard"),
            ("Bump pyyaml to 6.0.2", "standard"),
            ("Remove the unused import from selection.py", "standard"),
            ("Address the review comments on the PR", "standard"),
            ("Document the new helper function", "standard"),
            ("Refactor the helper to use a dataclass", "standard"),
            ("Analyze architecture trade-offs across multiple modules", "deep"),
            ("Compare approach A vs approach B for the cache layout", "deep"),
            ("Evaluate the design of the dispatcher", "deep"),
            ("Review authentication and authorization for vulnerabilities", None),
            ("Debug the failing request and inspect the stack trace", None),
            ("Why does the build break on Windows?", None),
            ("Read the error and tell me what's wrong", None),
            ("The app crashes on startup, look at it", None),
            ("What should I do next?", None),
            ("How should we structure the plugin?", None),
            ("Summarize the router policy and use Haiku", None),
            ("Implement this change with model=sonnet", None),
            ("Deploy the service to production", None),
            ("Migrate the database schema", None),
            ("Explain how error handling works in cache.py", "quick"),
        )
        mismatches = [
            (prompt, expected, getattr(recommend_profile(prompt), "tier", None))
            for prompt, expected in matrix
            if getattr(recommend_profile(prompt), "tier", None) != expected
        ]
        self.assertGreaterEqual(len(matrix) - len(mismatches), 28, mismatches)

    def test_keeps_high_risk_debugging_and_uncertain_requests_with_host(self):
        prompts = (
            "Review authentication and authorization for vulnerabilities",
            "Debug the failing request and inspect the stack trace",
            "What should I do next?",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertIsNone(recommend_profile(prompt))

    def test_explicit_model_choice_suppresses_recommendation(self):
        self.assertIsNone(
            recommend_profile("Summarize the router policy and use Haiku")
        )
        self.assertIsNone(recommend_profile("Implement this change with model=sonnet"))

    def test_profile_mappings_match_host_capabilities(self):
        self.assertEqual(
            profile_for("claude", "quick").model,
            "haiku",
        )
        self.assertEqual(profile_for("claude", "quick").effort, "low")
        self.assertEqual(profile_for("claude", "standard").model, "sonnet")
        self.assertEqual(profile_for("claude", "standard").effort, "medium")
        self.assertEqual(profile_for("claude", "deep").model, "opus")
        self.assertEqual(profile_for("claude", "deep").effort, "high")
        self.assertEqual(profile_for("copilot", "quick").model, "gpt-5-mini")
        self.assertIsNone(profile_for("copilot", "quick").effort)
        self.assertEqual(profile_for("copilot", "standard").model, "gpt-6-luna")
        self.assertIsNone(profile_for("copilot", "standard").effort)
        self.assertEqual(
            profile_for("copilot", "deep").model,
            "claude-sonnet-4.6",
        )
        self.assertIsNone(profile_for("copilot", "deep").effort)

    def test_native_agent_frontmatter_matches_profile_mapping(self):
        host_profiles = {
            "claude": (
                ("quick", "quick-reader.md"),
                ("standard", "standard-worker.md"),
                ("deep", "deep-investigator.md"),
            ),
            "copilot": (
                ("quick", "auto-router-quick-reader.agent.md"),
                ("standard", "auto-router-standard-worker.agent.md"),
                ("deep", "auto-router-deep-investigator.agent.md"),
            ),
        }
        for host, profiles in host_profiles.items():
            directory = (
                ROUTER_DIR / "agents"
                if host == "claude"
                else ROUTER_DIR / "com.github.copilot" / "agents"
            )
            for tier, filename in profiles:
                with self.subTest(host=host, tier=tier):
                    profile = profile_for(host, tier)
                    content = (directory / filename).read_text(encoding="utf-8")
                    frontmatter = content.split("---", 2)[1]
                    metadata = yaml.safe_load(frontmatter)
                    self.assertEqual(metadata["model"], profile.model)
                    if host == "claude":
                        self.assertEqual(metadata["name"], profile.profile_id)
                        self.assertEqual(metadata["effort"], profile.effort)
                    else:
                        self.assertEqual(metadata["name"], profile.agent_name)
                        self.assertNotIn("effort", metadata)

    def test_prompt_hooks_are_registered_for_both_hosts(self):
        claude_hooks = json.loads(
            (ROUTER_DIR / "hooks" / "hooks.json").read_text(encoding="utf-8")
        )["hooks"]
        copilot_hooks = json.loads(
            (
                ROUTER_DIR
                / "com.github.copilot"
                / "hooks"
                / "hooks.json"
            ).read_text(encoding="utf-8")
        )["hooks"]
        claude_command = claude_hooks["UserPromptSubmit"][0]["hooks"][0]["args"]
        copilot_command = copilot_hooks["userPromptTransformed"][0]["bash"]
        self.assertIn("selection_hook.py", claude_command[0])
        self.assertIn("selection_hook.py", copilot_command)

    def test_enabled_flag_defaults_on_and_supports_legacy_name(self):
        self.assertTrue(auto_selection_enabled())
        self.assertFalse(auto_selection_enabled("false"))
        self.assertTrue(auto_selection_enabled("enabled"))
        with self.assertRaises(ValueError):
            auto_selection_enabled("sometimes")

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(selection_enabled_from_environment())
        with mock.patch.dict(
            os.environ,
            {"COPILOT_ROUTER_AUTO_SELECTION_ENABLED": "off"},
            clear=True,
        ):
            self.assertFalse(selection_enabled_from_environment())


class PromptHookAdapterTests(unittest.TestCase):
    def test_writer_hint_uses_skill_and_host_backend_without_native_agent_advice(self):
        prompt = "Generate repetitive boilerplate matching the reference style"
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            os.environ, {
                "AUTO_ROUTER_WRITER_SELECTION_ENABLED": "true",
                "AUTO_ROUTER_TELEMETRY_FILE": str(Path(directory) / "telemetry.jsonl"),
            }
        ):
            for host in ("copilot", "claude"):
                with self.subTest(host=host):
                    result = process_prompt_event(host, {"prompt": prompt})
                    hint = (
                        result["hookSpecificOutput"]["additionalContext"]
                        if host == "claude"
                        else result["modifiedTransformedPrompt"]
                    )
                    self.assertIn("bulk-writer", hint)
                    self.assertNotIn("use the native agent", hint)
                    self.assertNotIn("no CLI subprocess", hint)
                    self.assertEqual(
                        process_prompt_event(host, {"prompt": hint}), {}
                    )
                    events = [
                        json.loads(line) for line in
                        (Path(directory) / "telemetry.jsonl").read_text(
                            encoding="utf-8"
                        ).splitlines()
                    ]
                    self.assertIn(f"--request-id {events[-1]['request_id']}", hint)
                    self.assertEqual(events[-1]["event_type"], "profile_recommendation")
                    self.assertEqual(events[-1]["profile"], "bulk-writer")
                    self.assertNotIn("prompt", events[-1])

    def test_claude_receives_context_for_native_agent(self):
        result = process_prompt_event(
            "claude",
            {"prompt": "Summarize the request lifecycle"},
        )
        context = result["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(
            result["hookSpecificOutput"]["hookEventName"],
            "UserPromptSubmit",
        )
        self.assertIn("auto-router:quick-reader", context)
        self.assertIn("native agent", context)

    def test_copilot_rewrites_transformed_prompt_without_losing_it(self):
        prompt = "Find the worker backend in the transformed request"
        result = process_prompt_event(
            "copilot",
            {"transformedPrompt": prompt, "prompt": "ignored original"},
        )
        modified = result["modifiedTransformedPrompt"]
        self.assertTrue(modified.startswith(prompt))
        self.assertIn("auto-router-quick-reader", modified)
        self.assertNotIn("ignored original", modified)

    def test_disabled_or_already_routed_prompt_emits_no_guidance(self):
        prompt = "Summarize the request lifecycle"
        self.assertEqual(
            process_prompt_event("claude", {"prompt": prompt}, enabled=False),
            {},
        )
        self.assertEqual(
            process_prompt_event(
                "copilot",
                {
                    "prompt": (
                        f"{prompt}\n\nAuto Router profile recommendation: "
                        "auto-router-quick-reader"
                    )
                },
            ),
            {},
        )

    def test_unknown_host_is_reported(self):
        with self.assertRaises(ValueError):
            process_prompt_event("unknown", {"prompt": "Summarize this"})


if __name__ == "__main__":
    unittest.main()
