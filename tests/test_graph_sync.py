import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from router import graph_sync  # noqa: E402


def _init_git_repo(repo: Path) -> str:
    subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, capture_output=True, check=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


class GraphSyncTests(unittest.TestCase):
    def test_build_then_noop_then_incremental_update_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            data_dir = base / "data"
            sha1 = _init_git_repo(repo)
            commands: list[list[str]] = []

            real_run = subprocess.run

            def fake_run(cmd, **kwargs):
                if cmd and cmd[0] == "git":
                    return real_run(cmd, **kwargs)
                commands.append(cmd)
                db_dir = repo / ".code-review-graph"
                db_dir.mkdir(exist_ok=True)
                (db_dir / "graph.db").write_bytes(b"sqlite")
                return SimpleNamespace(returncode=0, stdout="ok", stderr="")

            with (
                mock.patch.dict(os.environ, {"AUTO_ROUTER_DATA_DIR": str(data_dir)}, clear=False),
                mock.patch.object(graph_sync, "resolve_graph_prefix", return_value=(["crg"], "binary")),
            ):
                missing_state = graph_sync.inspect_graph_state(repo)
                self.assertEqual(missing_state["graph_status"], "missing")

                with mock.patch("router.graph_sync.subprocess.run", side_effect=fake_run):
                    res_build = graph_sync.sync_graph(repo, wait=True)
                self.assertEqual(res_build["status"], "synced")
                self.assertEqual(res_build["action"], "build")
                self.assertEqual(commands[-1][1], "build")

                # Immediate re-sync with same HEAD & clean tree is a fast noop.
                fresh_state = graph_sync.inspect_graph_state(repo)
                self.assertEqual(fresh_state["graph_status"], "fresh")
                with mock.patch("router.graph_sync.subprocess.run", side_effect=fake_run):
                    res_noop = graph_sync.sync_graph(repo, wait=True)
                self.assertEqual(res_noop["status"], "fresh")
                self.assertEqual(res_noop["action"], "noop")

                # Advance HEAD -> stale -> incremental update.
                (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
                subprocess.run(["git", "commit", "-am", "bump"], cwd=repo, capture_output=True, check=True)
                stale_state = graph_sync.inspect_graph_state(repo)
                self.assertEqual(stale_state["graph_status"], "stale")
                self.assertEqual(stale_state["built_at_commit"], sha1)

                with mock.patch("router.graph_sync.subprocess.run", side_effect=fake_run):
                    res_upd = graph_sync.sync_graph(repo, wait=True)
                self.assertEqual(res_upd["status"], "synced")
                self.assertEqual(res_upd["action"], "update")
                self.assertEqual(commands[-1][1], "update")

    def test_background_trigger_respects_cooldown_lock_and_opt_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            data_dir = base / "data"
            _init_git_repo(repo)

            with (
                mock.patch.dict(os.environ, {"AUTO_ROUTER_DATA_DIR": str(data_dir)}, clear=False),
                mock.patch.object(graph_sync, "resolve_graph_prefix", return_value=(["crg"], "binary")),
                mock.patch("router.graph_sync.subprocess.Popen", return_value=SimpleNamespace(pid=9999)) as popen,
            ):
                first = graph_sync.maybe_sync_in_background(repo)
                self.assertIsNotNone(first)
                self.assertEqual(first["status"], "scheduled")
                self.assertEqual(popen.call_count, 1)

                # Immediate second prompt respects cooldown and avoids second spawn.
                second = graph_sync.maybe_sync_in_background(repo)
                self.assertIsNotNone(second)
                self.assertEqual(second["status"], "cooldown_skipped")
                self.assertEqual(popen.call_count, 1)

            with mock.patch.dict(os.environ, {"AUTO_ROUTER_AUTO_GRAPH_SYNC": "false"}, clear=False):
                self.assertIsNone(graph_sync.maybe_sync_in_background(repo))

    def test_install_git_hooks_chains_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _init_git_repo(repo)

            existing_hook = repo / ".git" / "hooks" / "post-commit"
            existing_hook.write_text("#!/usr/bin/env sh\necho custom hook\n", encoding="utf-8")

            res1 = graph_sync.install_git_hooks(repo)
            self.assertEqual(len(res1["hooks"]), 2)
            text1 = existing_hook.read_text(encoding="utf-8")
            self.assertIn("echo custom hook", text1)
            self.assertEqual(text1.count(graph_sync._GIT_HOOK_BEGIN), 1)

            graph_sync.install_git_hooks(repo)
            text2 = existing_hook.read_text(encoding="utf-8")
            self.assertEqual(text2.count(graph_sync._GIT_HOOK_BEGIN), 1)

    def test_resolve_graph_prefix_prefers_pinned_uvx_over_outdated_binary(self):
        with (
            mock.patch(
                "router.graph_sync.shutil.which",
                side_effect=lambda name: {
                    "code-review-graph": "/usr/local/bin/code-review-graph",
                    "uvx": "/opt/bin/uvx",
                }.get(name),
            ),
            mock.patch(
                "router.graph_sync.subprocess.run",
                return_value=SimpleNamespace(returncode=0, stdout="code-review-graph 2.3.5\n", stderr=""),
            ),
        ):
            resolved = graph_sync.resolve_graph_prefix()
        self.assertEqual(resolved, (["/opt/bin/uvx", graph_sync.PACKAGE_SPEC], "uvx"))

    def test_update_falls_back_to_build_when_db_from_other_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            data_dir = base / "data"
            _init_git_repo(repo)
            (repo / ".code-review-graph").mkdir()
            (repo / ".code-review-graph" / "graph.db").write_bytes(b"win")
            actions: list[str] = []
            real_run = subprocess.run

            def fake_run(cmd, **kwargs):
                if cmd and cmd[0] == "git":
                    return real_run(cmd, **kwargs)
                actions.append(cmd[1])
                if cmd[1] == "update":
                    return SimpleNamespace(
                        returncode=1,
                        stdout="",
                        stderr="Error: it was built with a different repository root. Rebuild it.",
                    )
                return SimpleNamespace(returncode=0, stdout="built", stderr="")

            with (
                mock.patch.dict(os.environ, {"AUTO_ROUTER_DATA_DIR": str(data_dir)}, clear=False),
                mock.patch.object(graph_sync, "resolve_graph_prefix", return_value=(["crg"], "binary")),
                mock.patch("router.graph_sync.subprocess.run", side_effect=fake_run),
            ):
                res = graph_sync.sync_graph(repo, wait=True)
            self.assertEqual(res["status"], "synced")
            self.assertEqual(res["action"], "build")
            self.assertEqual(actions, ["update", "build"])


if __name__ == "__main__":
    unittest.main()
