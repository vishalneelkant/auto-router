import contextlib
import io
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
            "mcp.json": "${PLUGIN_ROOT}",
        }
        for name, root_var in cases.items():
            with self.subTest(config=name):
                server = json.loads((ROOT / name).read_text(encoding="utf-8"))["mcpServers"]["code-review-graph"]
                self.assertEqual(server["args"], [root_var + "/scripts/run_graph_server.py"])
        self.assertTrue((ROOT / "scripts" / "run_graph_server.py").is_file())

    def test_portable_manifest_uses_fixed_component_discovery(self):
        manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(
            manifest["$schema"],
            "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        )
        self.assertNotIn("mcpServers", manifest)
        self.assertFalse((ROOT / ".copilot.mcp.json").exists())
        self.assertTrue(
            (ROOT / "com.github.copilot" / "hooks" / "hooks.json").is_file()
        )

    def test_portable_mcp_has_one_typed_server(self):
        config = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(set(config), {"$schema", "mcpServers"})
        self.assertEqual(
            config["$schema"],
            "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        )
        self.assertEqual(set(config["mcpServers"]), {"code-review-graph", "auto-router-writer"})
        self.assertEqual(
            config["mcpServers"]["code-review-graph"],
            {
                "type": "stdio",
                "command": "python",
                "args": ["${PLUGIN_ROOT}/scripts/run_graph_server.py"],
            },
        )

    def test_claude_keeps_its_separate_host_config(self):
        manifest = json.loads(
            (ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["mcpServers"], "./.mcp.json")
        portable_manifest = json.loads(
            (ROOT / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["version"], portable_manifest["version"])
        config = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(set(config["mcpServers"]), {"code-review-graph", "auto-router-writer"})
        self.assertEqual(
            config["mcpServers"]["code-review-graph"]["command"], "python3"
        )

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


class GraphServerStartupTests(unittest.TestCase):
    def run_launcher(self, command, *, return_code=0, error=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(run_graph_server, "resolve_command", return_value=command),
            mock.patch.object(
                run_graph_server.subprocess,
                "call",
                return_value=return_code,
                side_effect=error,
            ) as call,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            result = run_graph_server.main()
        self.assertEqual(stdout.getvalue(), "", "Launcher polluted MCP protocol stdout")
        if command is None:
            call.assert_not_called()
        else:
            call.assert_called_once_with(command)
        return result, stderr.getvalue()

    def test_missing_server_and_installers_fail_with_install_guidance(self):
        result, diagnostics = self.run_launcher(None)
        self.assertEqual(result, 1)
        self.assertIn("neither uvx nor pipx is available", diagnostics)
        self.assertIn(run_graph_server.PACKAGE_SPEC, diagnostics)

    def test_successful_server_exit_is_preserved(self):
        result, diagnostics = self.run_launcher(["graph-server", "serve"])
        self.assertEqual(result, 0)
        self.assertEqual(diagnostics, "")

    def test_unsuccessful_server_exit_fails_with_explicit_diagnostics(self):
        for command in (
            ["graph-server", "serve"],
            ["uvx", run_graph_server.PACKAGE_SPEC, "serve"],
            ["pipx", "run", run_graph_server.PACKAGE_SPEC, "serve"],
        ):
            with self.subTest(command=command):
                result, diagnostics = self.run_launcher(command, return_code=7)
                self.assertEqual(result, 7)
                self.assertIn(command[0], diagnostics)
                self.assertIn("exit code 7", diagnostics)
                self.assertIn("Graph tools are unavailable", diagnostics)

    def test_os_launch_errors_fail_without_a_traceback(self):
        for error in (
            FileNotFoundError("executable disappeared"),
            PermissionError("execution denied"),
        ):
            with self.subTest(error=type(error).__name__):
                result, diagnostics = self.run_launcher(
                    ["graph-server", "serve"], error=error
                )
                self.assertEqual(result, 1)
                self.assertIn("could not start", diagnostics)
                self.assertIn(str(error), diagnostics)

    def test_signal_termination_maps_to_a_portable_failure_status(self):
        result, diagnostics = self.run_launcher(
            ["graph-server", "serve"], return_code=-15
        )
        self.assertEqual(result, 1)
        self.assertIn("exit code -15", diagnostics)


if __name__ == "__main__":
    unittest.main()
