import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from router import dispatcher, gain  # noqa: E402
from router.contracts import ExecutionKind, WorkerResult  # noqa: E402


class WriterCliAndGainTests(unittest.TestCase):
    def test_cli_stage_preview_apply_and_gain_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            staging = base / "staging"
            telemetry = base / "telemetry.jsonl"

            env = {
                "AUTO_ROUTER_STAGING_DIR": str(staging),
                "AUTO_ROUTER_TELEMETRY_FILE": str(telemetry),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                # 1. Stage direct content.
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = dispatcher.main(
                        [
                            "stage",
                            "--cwd",
                            str(repo),
                            "--target",
                            "generated/hello.py",
                            "--content",
                            "def hi():\n    return 'hello'\n",
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)
                staged = json.loads(buf.getvalue())
                art_id = staged["artifact_id"]
                self.assertFalse((repo / "generated" / "hello.py").exists())

                # 2. Preview diff via CLI.
                prev_buf = io.StringIO()
                with redirect_stdout(prev_buf):
                    rc = dispatcher.main(["preview", art_id, "--json"])
                self.assertEqual(rc, 0)
                previewed = json.loads(prev_buf.getvalue())
                self.assertIn("def hi():", previewed["diff"])

                # 3. Apply in 1 step (--approve).
                apply_buf = io.StringIO()
                with redirect_stdout(apply_buf):
                    rc = dispatcher.main(["apply", art_id, "--approve", "--json"])
                self.assertEqual(rc, 0)
                applied = json.loads(apply_buf.getvalue())
                self.assertEqual(applied["state"], "applied")
                self.assertTrue((repo / "generated" / "hello.py").is_file())

                # 4. Gain report counts staged -> previewed -> approved -> applied.
                telemetry_events = gain.read_events(telemetry)
                report = gain.build_report(
                    telemetry_events,
                    source_file=telemetry,
                    read_result=gain.ReadResult(telemetry_events, len(telemetry_events), 0),
                )
                usage = report["writer_usage"]
                self.assertEqual(usage["status"], "applied")
                self.assertEqual(usage["staged_count"], 1)
                self.assertEqual(usage["previewed_count"], 1)
                self.assertEqual(usage["approved_count"], 1)
                self.assertEqual(usage["applied_count"], 1)
                self.assertEqual(usage["rejected_count"], 0)

    def test_execute_stage_flag_stages_worker_output_and_omits_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            (repo / "ref.py").write_text("x = 1\n", encoding="utf-8")
            staging = base / "staging"
            telemetry = base / "telemetry.jsonl"

            fake_result = WorkerResult(
                schema_version=1,
                request_id="req-stage-1",
                capability="bulk-writer",
                execution_kind=ExecutionKind.WORKER,
                output_schema="candidate_batch",
                summary="Generated",
                references=("ref.py",),
                payload={
                    "model": "gpt-6-luna",
                    "worker_output": {
                        "schema_version": 1,
                        "kind": "candidate_batch",
                        "artifacts": [{"target": "out/new.py", "content": "VALUE_MARKER = 42\n"}],
                    },
                },
            )

            class StubDispatcher:
                _telemetry_destination = telemetry

                def execute(self, request):
                    return fake_result

            env = {
                "AUTO_ROUTER_STAGING_DIR": str(staging),
                "AUTO_ROUTER_TELEMETRY_FILE": str(telemetry),
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("router.dispatcher._build_dispatcher_from_namespace", return_value=StubDispatcher()),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = dispatcher.main(
                        [
                            "execute",
                            "--operation",
                            "generate",
                            "--risk",
                            "low",
                            "--expected-output",
                            "candidate_batch",
                            "--question",
                            "Generate out/new.py",
                            "--paths",
                            str(repo / "ref.py"),
                            "--references",
                            str(repo / "ref.py"),
                            "--targets",
                            "out/new.py",
                            "--cwd",
                            str(repo),
                            "--stage",
                        ]
                    )
                self.assertEqual(rc, 0)
                parsed = json.loads(buf.getvalue())
                self.assertNotIn("worker_output", parsed["payload"])
                self.assertNotIn("VALUE_MARKER", buf.getvalue())
                self.assertIn("artifact_id", parsed["payload"]["staged"])
                self.assertFalse((repo / "out" / "new.py").exists())

    def test_nested_worker_subprocess_cannot_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            staging = base / "staging"

            with mock.patch.dict(os.environ, {"AUTO_ROUTER_STAGING_DIR": str(staging)}, clear=False):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    dispatcher.main(
                        [
                            "stage",
                            "--cwd",
                            str(repo),
                            "--target",
                            "guarded.txt",
                            "--content",
                            "data\n",
                            "--json",
                        ]
                    )
                art_id = json.loads(buf.getvalue())["artifact_id"]

            with mock.patch.dict(
                os.environ,
                {"AUTO_ROUTER_STAGING_DIR": str(staging), "AUTO_ROUTER_NESTED": "1"},
                clear=False,
            ):
                rc = dispatcher.main(["apply", art_id, "--approve"])
                self.assertEqual(rc, 1)
                self.assertFalse((repo / "guarded.txt").exists())


if __name__ == "__main__":
    unittest.main()
