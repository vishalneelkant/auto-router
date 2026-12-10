import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from router import dispatcher, doctor  # noqa: E402


class DoctorTests(unittest.TestCase):
    def test_doctor_flags_broken_antigravity_and_unpriced_model_and_fixes_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "home"
            repo = base / "repo"
            repo.mkdir()
            plugin_dir = home / ".gemini" / "config" / "plugins" / "auto-router"
            (plugin_dir / "hooks").mkdir(parents=True)
            (plugin_dir / "hooks" / "antigravity_hook.py").write_text("# stub", encoding="utf-8")
            (plugin_dir / "plugin.json").write_text('{"name":"auto-router","version":"0.0.1"}', encoding="utf-8")
            (plugin_dir / "hooks.json").write_text(
                json.dumps({"auto-router": {"PreInvocation": [{"command": "/nonexistent/bin/python3 ./hooks/antigravity_hook.py"}]}}),
                encoding="utf-8",
            )
            (plugin_dir / "mcp_config.json").write_text(
                json.dumps({"mcpServers": {"auto-router-code-review-graph": {"command": "/nonexistent/bin/python3", "args": [str(plugin_dir / "scripts" / "run_graph_server.py")]}}}),
                encoding="utf-8",
            )

            metrics_file = base / "metrics.jsonl"
            metrics_file.write_text(
                json.dumps(
                    {
                        "request_id": "r1",
                        "profile": "bulk-reader",
                        "model": "mystery-unpriced-99",
                        "estimated_source_tokens": 2000,
                        "worker_input_tokens": 400,
                        "worker_output_tokens": 100,
                        "returned_summary_tokens": 150,
                        "success": True,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            with (
                mock.patch("router.doctor.resolve_graph_prefix", return_value=(["crg"], "binary")) if hasattr(doctor, "resolve_graph_prefix") else mock.patch("router.graph_sync.resolve_graph_prefix", return_value=(["crg"], "binary")),
                mock.patch("router.doctor.shutil.which", return_value=None),
                mock.patch("workers.resolver.resolve_copilot_launcher", side_effect=RuntimeError("missing")),
                mock.patch("workers.claude_backend.resolve_claude_launcher", return_value=["/bin/claude"]),
                mock.patch(
                    "router.doctor.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stdout='{"loggedIn": false}', stderr=""),
                ),
            ):
                report = doctor.run_doctor(
                    repo_root=repo,
                    home=home,
                    source_dir=str(ROOT),
                    fix=False,
                    metrics_file=metrics_file,
                )

            by_id = {c["id"]: c for c in report["checks"]}
            self.assertEqual(by_id["host.antigravity"]["status"], "fail")
            self.assertEqual(by_id["host.claude"]["status"], "warn")
            self.assertIn("loggedIn: false", by_id["host.claude"]["summary"])
            self.assertEqual(by_id["pricing.telemetry"]["status"], "warn")
            self.assertIn("mystery-unpriced-99", by_id["pricing.telemetry"]["summary"])
            self.assertEqual(by_id["graph.repo_state"]["status"], "warn")
            self.assertEqual(report["overall"], "fail")

            # Running --fix repairs Antigravity bundle & syncs graph.
            def fake_sync(r, **kwargs):
                db_dir = Path(r) / ".code-review-graph"
                db_dir.mkdir(exist_ok=True)
                (db_dir / "graph.db").write_bytes(b"db")
                return {"status": "synced", "action": "build", "repo_root": str(r)}

            with (
                mock.patch("router.graph_sync.resolve_graph_prefix", return_value=(["crg"], "binary")),
                mock.patch("router.doctor.sync_graph", side_effect=fake_sync),
                mock.patch("workers.resolver.resolve_copilot_launcher", return_value=["/bin/copilot"]),
                mock.patch("workers.claude_backend.resolve_claude_launcher", return_value=["/bin/claude"]),
                mock.patch(
                    "router.doctor.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stdout='{"loggedIn": true}', stderr=""),
                ),
                mock.patch(
                    "router.graph_sync.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stdout='{"built_at_commit":null,"build_incomplete":false,"nodes":10,"edges":20,"files":2}', stderr=""),
                ),
            ):
                fixed_report = doctor.run_doctor(
                    repo_root=repo,
                    home=home,
                    source_dir=str(ROOT),
                    fix=True,
                )
            fixed_by_id = {c["id"]: c for c in fixed_report["checks"]}
            self.assertEqual(fixed_by_id["host.antigravity"]["status"], "ok")
            actions = {item["action"] for item in fixed_report["fixes_applied"]}
            self.assertIn("repair_antigravity", actions)
            self.assertIn("sync_graph", actions)

    def test_cli_doctor_json_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            buf = io.StringIO()
            with (
                mock.patch("workers.resolver.resolve_copilot_launcher", return_value=["/bin/copilot"]),
                mock.patch("workers.claude_backend.resolve_claude_launcher", side_effect=RuntimeError("none")),
                mock.patch("router.doctor.inspect_graph_state", return_value={
                    "repo_root": str(ROOT),
                    "is_git": True,
                    "db_path": str(ROOT / ".code-review-graph" / "graph.db"),
                    "db_exists": True,
                    "runner_available": True,
                    "runner_kind": "uvx",
                    "runner_prefix": ["uvx", "code-review-graph==2.3.9"],
                    "legacy_cli": False,
                    "graph_status": "fresh",
                    "reason": "Graph index matches current repository state.",
                    "crg_status": {"nodes": 1, "edges": 1, "files": 1},
                }),
                redirect_stdout(buf),
            ):
                rc = dispatcher.main(
                    [
                        "doctor",
                        "--repo",
                        str(ROOT),
                        "--home",
                        str(fake_home),
                        "--source-dir",
                        str(ROOT),
                        "--no-auth-probe",
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertIn("checks", parsed)
            self.assertEqual(parsed["counts"]["fail"], 0)


if __name__ == "__main__":
    unittest.main()
