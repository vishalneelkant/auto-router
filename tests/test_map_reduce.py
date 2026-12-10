import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.cache import RouterCache
from router.contracts import WorkerResult
from router.dispatcher import RouterDispatcher, build_parser, build_request_from_cli


def _summary(text: str, references: list[str] | None = None) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "kind": "summary",
            "summary": text,
            "references": references or [],
        },
        ensure_ascii=False,
    )


class MapReduceTests(unittest.TestCase):
    def execute(self, runner, *, question="Which functions exist?", prompt_limit=4000):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.py"
            source.write_text("x = '123456789'\n" * 400, encoding="utf-8")
            dispatcher = RouterDispatcher(
                cache=RouterCache(root / "cache", ttl_seconds=60, max_total_bytes=100000),
                subprocess_runner=runner,
                telemetry_destination=root / "telemetry.jsonl",
            )
            request = build_request_from_cli(
                build_parser().parse_args(
                    [
                        "execute",
                        "--operation",
                        "read",
                        "--risk",
                        "low",
                        "--intent",
                        question,
                        "--paths",
                        str(source),
                    ]
                )
            )
            with (
                mock.patch.object(dispatcher._resolver, "MAX_PROMPT_CHARS", prompt_limit),
                mock.patch.object(
                    dispatcher._resolver,
                    "resolve_copilot_launcher",
                    return_value=["copilot"],
                ),
            ):
                return dispatcher.execute(request)

    @staticmethod
    def completed(stdout: str):
        return subprocess.CompletedProcess(args=["x"], returncode=0, stdout=stdout, stderr="")

    def test_every_chunk_carries_the_question_and_reduce_merges(self):
        prompts: list[str] = []

        def runner(command, **kwargs):
            prompt = " ".join(command)
            prompts.append(prompt)
            if "Partial summaries" in prompt:
                return self.completed(_summary("Merged answer — ünïcode ✓"))
            return self.completed(_summary("Chunk part", ["large.py:L1-L5"]))

        result = self.execute(runner)

        self.assertIsInstance(result, WorkerResult)
        self.assertEqual(result.summary, "Merged answer — ünïcode ✓")
        chunk_prompts = [p for p in prompts if "Partial summaries" not in p]
        self.assertGreater(len(chunk_prompts), 1)
        self.assertTrue(all("Which functions exist?" in p for p in chunk_prompts))
        self.assertTrue(all("<file path=" in p for p in chunk_prompts))
        self.assertTrue(all(reference.startswith("large.py:L") for reference in result.references))

    def test_reduce_failure_falls_back_to_plain_merge(self):
        def runner(command, **kwargs):
            if "Partial summaries" in " ".join(command):
                return self.completed("not json")
            return self.completed(_summary("Same part"))

        result = self.execute(runner)

        self.assertIsInstance(result, WorkerResult)
        self.assertIn("Same part", result.summary)
        self.assertEqual(result.summary.count("Same part"), 1)
        self.assertIn("without a synthesis pass", result.summary)

    def test_partial_chunk_failure_is_reported(self):
        calls = {"count": 0}

        def runner(command, **kwargs):
            prompt = " ".join(command)
            if "Partial summaries" in prompt:
                return self.completed(_summary("Merged"))
            calls["count"] += 1
            if "Chunk 1 of" in prompt:
                return self.completed("garbage")
            return self.completed(_summary("ok part"))

        result = self.execute(runner)

        self.assertIsInstance(result, WorkerResult)
        self.assertIn("Coverage is incomplete", result.summary)

    def test_all_chunks_failing_returns_fallback(self):
        result = self.execute(lambda command, **kwargs: self.completed("garbage"))
        self.assertNotIsInstance(result, WorkerResult)

    def test_worker_output_is_decoded_as_utf8(self):
        seen = {}

        def runner(command, **kwargs):
            seen.update(kwargs)
            return self.completed(_summary("fine"))

        self.execute(runner, prompt_limit=24000)

        self.assertEqual(seen["encoding"], "utf-8")
        self.assertEqual(seen["errors"], "replace")


if __name__ == "__main__":
    unittest.main()
