import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_graph_server  # noqa: E402


class McpManifestTests(unittest.TestCase):
    def test_server_configs_launch_the_shared_launcher(self):
        cases = {
            ".mcp.json": "${CLAUDE_PLUGIN_ROOT}",
            ".copilot.mcp.json": "${PLUGIN_ROOT}",
        }
        for name, root_var in cases.items():
            with self.subTest(config=name):
                server = json.loads((ROOT / name).read_text(encoding="utf-8"))["mcpServers"]["code-review-graph"]
                self.assertEqual(server["args"], [root_var + "/scripts/run_graph_server.py"])
        self.assertTrue((ROOT / "scripts" / "run_graph_server.py").is_file())

    def test_manifests_reference_their_host_config(self):
        cases = {"plugin.json": ".copilot.mcp.json", ".claude-plugin/plugin.json": "./.mcp.json"}
        for manifest, expected in cases.items():
            with self.subTest(manifest=manifest):
                data = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
                self.assertEqual(data["mcpServers"], expected)
                self.assertTrue((ROOT / expected).is_file())

    def test_pinned_version_is_exact(self):
        self.assertRegex(run_graph_server.PACKAGE_SPEC, r"^code-review-graph==\d+\.\d+\.\d+$")


class ResolveCommandTests(unittest.TestCase):
    def resolve(self, available):
        with mock.patch("shutil.which", side_effect=lambda name: available.get(name)):
            return run_graph_server.resolve_command()

    def test_existing_install_is_reused_without_installing(self):
        command = self.resolve({"code-review-graph": "/bin/crg", "uvx": "/bin/uvx"})
        self.assertEqual(command, ["/bin/crg", "serve"])

    def test_falls_back_to_pinned_uvx(self):
        command = self.resolve({"uvx": "/bin/uvx"})
        self.assertEqual(command, ["/bin/uvx", run_graph_server.PACKAGE_SPEC, "serve"])

    def test_falls_back_to_pipx(self):
        command = self.resolve({"pipx": "/bin/pipx"})
        self.assertEqual(command, ["/bin/pipx", "run", run_graph_server.PACKAGE_SPEC, "serve"])

    def test_returns_none_when_nothing_available(self):
        self.assertIsNone(self.resolve({}))


if __name__ == "__main__":
    unittest.main()
