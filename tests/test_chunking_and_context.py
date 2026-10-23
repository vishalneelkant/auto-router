import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router import parent_model, prompt_context
from router.chunking import SourceFile, command_length, plan_chunks
from router.references import normalize_references


def _source(lines: int, quote: bool = False) -> str:
    text = 'x = "quoted value"' if quote else "value = 1"
    return "\n".join(f"{text}  # line {index}" for index in range(1, lines + 1))


class ChunkingTests(unittest.TestCase):
    def test_every_chunk_is_labelled_and_within_budget(self):
        files = [SourceFile("a.py", _source(400, quote=True)), SourceFile("b.py", _source(50))]
        budget = 3000
        chunks = plan_chunks(files, budget=budget)

        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertEqual(chunk.total, len(chunks))
            self.assertIn("<file path=", chunk.body)
            self.assertLessEqual(command_length(json.dumps(chunk.body)[1:-1]), budget)

    def test_no_line_is_lost_or_duplicated(self):
        chunks = plan_chunks([SourceFile("a.py", _source(300))], budget=2500)
        numbers = [
            int(match)
            for chunk in chunks
            for match in re.findall(r"^(\d+)\|", chunk.body, re.MULTILINE)
        ]
        self.assertEqual(numbers, list(range(1, 301)))

    def test_small_files_stay_whole(self):
        chunks = plan_chunks([SourceFile("a.py", "x = 1\n")], budget=5000)
        self.assertEqual(len(chunks), 1)
        self.assertEqual((chunks[0].spans[0].start, chunks[0].spans[0].end), (1, 1))


class ReferenceTests(unittest.TestCase):
    FILES = {"router/a.py": 100, "router/b.py": 10}

    def test_normalizes_forms_and_merges_ranges(self):
        result = normalize_references(
            ["a.py:1-20", "router/a.py:L15-L40", "b.py:3"], self.FILES
        )
        self.assertEqual(result, ["router/a.py:L1-L40", "router/b.py:L3-L3"])

    def test_clamps_ranges_and_drops_unknown_paths(self):
        result = normalize_references(
            ["router/b.py:5-999", "unknown:L103", "missing.py:1-2"], self.FILES
        )
        self.assertEqual(result, ["router/b.py:L5-L10"])

    def test_keeps_caller_supplied_references(self):
        self.assertIn(
            "other.py:7",
            normalize_references(["other.py:7"], self.FILES, keep=("other.py:7",)),
        )


class PromptContextTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict(
            os.environ,
            {"AUTO_ROUTER_DATA_DIR": self.directory.name},
            clear=False,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.directory.cleanup)

    def test_round_trip_redacts_secrets_and_truncates(self):
        key = prompt_context.session_key({"session_id": "s1"})
        prompt_context.save(key, "fix it password=hunter2 " + "y" * 5000, "gpt-6-luna")
        entry = prompt_context.load(key)

        self.assertNotIn("hunter2", entry["prompt"])
        self.assertLessEqual(len(entry["prompt"]), prompt_context.DEFAULT_MAX_CHARS)
        self.assertEqual(entry["model"], "gpt-6-luna")

    def test_expired_entry_is_ignored(self):
        key = prompt_context.session_key({"cwd": "/work"})
        prompt_context.save(key, "task")
        with mock.patch("router.prompt_context.time.time", return_value=10**10):
            self.assertIsNone(prompt_context.load(key))

    def test_opt_out_writes_nothing(self):
        with mock.patch.dict(os.environ, {prompt_context.ENABLED_ENV: "false"}):
            self.assertFalse(prompt_context.save("k", "task"))
            self.assertIsNone(prompt_context.load("k"))

    def test_file_name_is_hashed(self):
        key = prompt_context.session_key({"cwd": "C:/secret/project"})
        prompt_context.save(key, "task")
        names = [path.name for path in Path(self.directory.name).rglob("*.json")]
        self.assertEqual(len(names), 1)
        self.assertNotIn("secret", names[0])


class ParentModelTests(unittest.TestCase):
    def test_normalizes_identifiers(self):
        self.assertEqual(
            parent_model.normalize_model("Claude-Opus-4-8-20250101"), "claude-opus-4.8"
        )
        self.assertEqual(parent_model.normalize_model("gpt-6-luna"), "gpt-6-luna")
        self.assertIsNone(parent_model.normalize_model("  "))

    def test_environment_wins_over_event(self):
        with mock.patch.dict(os.environ, {"AUTO_ROUTER_PARENT_MODEL": "claude-sonnet-4.6"}):
            self.assertEqual(
                parent_model.detect_parent_model({"model": "gpt-6-luna"}),
                ("claude-sonnet-4.6", "env"),
            )

    def test_reads_latest_model_from_claude_transcript(self):
        with tempfile.TemporaryDirectory() as directory:
            transcript = Path(directory) / "t.jsonl"
            transcript.write_text(
                json.dumps({"message": {"model": "claude-haiku-4.5"}})
                + "\n"
                + json.dumps({"message": {"model": "claude-opus-4-8"}})
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"AUTO_ROUTER_PARENT_MODEL": ""}):
                self.assertEqual(
                    parent_model.detect_parent_model({"transcript_path": str(transcript)}),
                    ("claude-opus-4.8", "claude_transcript"),
                )

    def test_unknown_when_nothing_identifies_model(self):
        with mock.patch.dict(
            os.environ, {"AUTO_ROUTER_PARENT_MODEL": ""}
        ), mock.patch.object(
            parent_model.Path, "home", return_value=Path(tempfile.gettempdir()) / "no-home"
        ), mock.patch.object(parent_model.prompt_context, "load", return_value=None):
            self.assertEqual(parent_model.detect_parent_model({}), (None, None))


if __name__ == "__main__":
    unittest.main()
