import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.validation import (
    OutputValidationError,
    parse_worker_output,
    validate_candidate_targets,
)


class OutputValidationTests(unittest.TestCase):
    def test_candidate_targets_check_resolved_exclusions_and_collisions(self):
        original_resolve = Path.resolve
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            mappings = {
                root / "metadata" / "config": root / ".git" / "config",
                root / "settings.txt": root / ".env",
                root / "first.py": root / "shared.py",
                root / "second.py": root / "shared.py",
            }

            def resolve(path, *args, **kwargs):
                return mappings.get(path, original_resolve(path, *args, **kwargs))

            with mock.patch.object(Path, "resolve", autospec=True, side_effect=resolve):
                for targets in (
                    ["metadata/config"],
                    ["settings.txt"],
                    ["first.py", "second.py"],
                ):
                    with self.subTest(targets=targets):
                        with self.assertRaises(OutputValidationError):
                            validate_candidate_targets(
                                targets, repository_root=root, max_files=3
                            )

    def test_candidate_batch_normalizes_targets_and_keeps_complete_artifacts(self):
        payload = {
            "schema_version": 1,
            "kind": "candidate_batch",
            "artifacts": [
                {"target": "src\\first.py", "content": "FIRST = 1\n"},
                {"target": "src/second.py", "content": "SECOND = 2\n"},
            ],
        }
        with tempfile.TemporaryDirectory() as root:
            result = parse_worker_output(
                json.dumps(payload), "candidate_batch", 1000,
                repository_root=root,
                expected_targets=("src/first.py", "src/second.py"),
            )
        self.assertEqual(result["artifacts"][0]["target"], "src/first.py")
        self.assertEqual(result["artifacts"][1]["content"], "SECOND = 2\n")

    def test_candidate_batch_rejects_entire_invalid_or_incomplete_batch(self):
        cases = (
            [{"target": "../escape.py", "content": "x"}],
            [{"target": "C:\\outside.py", "content": "x"}],
            [{"target": "file.py:stream", "content": "x"}],
            [{"target": ".env", "content": "x"}],
            [{"target": ".git/config", "content": "x"}],
            [{"target": "src/first.py", "content": ""}],
            [{"target": "src/first.py", "content": "x"}],
            [{"target": "src/first.py", "content": "x"},
             {"target": "SRC/FIRST.py", "content": "y"}],
            [{"target": "src", "content": "x"},
             {"target": "src/first.py", "content": "y"}],
            [{"target": "src/first.py", "content": "x", "extra": True}],
        )
        with tempfile.TemporaryDirectory() as root:
            for artifacts in cases:
                with self.subTest(artifacts=artifacts):
                    with self.assertRaises(OutputValidationError):
                        parse_worker_output(
                            json.dumps({
                                "schema_version": 1, "kind": "candidate_batch",
                                "artifacts": artifacts,
                            }),
                            "candidate_batch", 2000, repository_root=root,
                            expected_targets=("src/first.py", "src/second.py"),
                        )

    def test_candidate_batch_requires_targets_and_enforces_artifact_budget(self):
        payload = json.dumps({
            "schema_version": 1, "kind": "candidate_batch",
            "artifacts": [{"target": "one.py", "content": "x"},
                          {"target": "two.py", "content": "y"}],
        })
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(OutputValidationError, "require"):
                parse_worker_output(payload, "candidate_batch", 1000)
            with self.assertRaisesRegex(OutputValidationError, "between"):
                parse_worker_output(
                    payload, "candidate_batch", 1000, repository_root=root,
                    expected_targets=("one.py", "two.py"), max_files=1,
                )

    def test_accepts_summary_schema(self):
        payload = {
            "schema_version": 1,
            "kind": "summary",
            "summary": "The request is routed by operation.",
            "references": ["router/policy.py"],
        }

        result = parse_worker_output(json.dumps(payload), "summary", 1000)

        self.assertEqual(result, payload)

    def test_rejects_unknown_summary_field(self):
        payload = {
            "schema_version": 1,
            "kind": "summary",
            "summary": "text",
            "references": [],
            "unexpected": True,
        }

        with self.assertRaisesRegex(OutputValidationError, "unknown fields"):
            parse_worker_output(json.dumps(payload), "summary", 1000)

    def test_accepts_candidate_code_schema(self):
        payload = {
            "schema_version": 1,
            "kind": "candidate_code",
            "content": "class Example: pass",
            "language": "python",
        }

        result = parse_worker_output(json.dumps(payload), "candidate_code", 1000)

        self.assertEqual(result["content"], "class Example: pass")

    def test_rejects_oversized_output(self):
        with self.assertRaisesRegex(OutputValidationError, "exceeds"):
            parse_worker_output("x" * 11, "summary", 10)


if __name__ == "__main__":
    unittest.main()
