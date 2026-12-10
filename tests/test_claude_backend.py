import sys
import unittest
from pathlib import Path
from unittest import mock

WORKERS_DIR = Path(__file__).resolve().parents[1] / "workers"
sys.path.insert(0, str(WORKERS_DIR))

import claude_backend


class ClaudeBackendTests(unittest.TestCase):
    def test_builds_non_interactive_text_command_without_tools(self):
        with mock.patch.object(
            claude_backend,
            "resolve_claude_launcher",
            return_value=["claude"],
        ):
            command = claude_backend.build_claude_command(
                "test-model", "test prompt"
            )

        self.assertEqual(
            command,
            [
                "claude",
                "--safe-mode",
                "--tools",
                "",
                "--disallowedTools",
                "mcp__*",
                "--output-format",
                "text",
                "--model",
                "test-model",
                "-p",
                "test prompt",
            ],
        )

    def test_resolves_native_launcher_from_path(self):
        with mock.patch.object(
            claude_backend, "_is_windows", return_value=False
        ), mock.patch.object(
            claude_backend.shutil,
            "which",
            return_value="/usr/bin/claude",
        ):
            launcher = claude_backend.resolve_claude_launcher()

        self.assertEqual(launcher, ["/usr/bin/claude"])

    def test_resolves_windows_npm_launcher_through_node(self):
        command_launcher = Path("npm-bin") / "claude.cmd"
        cli_script = (
            command_launcher.resolve().parent
            / "node_modules"
            / "@anthropic-ai"
            / "claude-code"
            / "cli.js"
        )

        def which(name):
            return {
                "claude": str(command_launcher),
                "node": "node.exe",
            }.get(name)

        with mock.patch.object(
            claude_backend, "_is_windows", return_value=True
        ), mock.patch.object(
            claude_backend.shutil,
            "which",
            side_effect=which,
        ), mock.patch.object(Path, "is_file", return_value=True):
            launcher = claude_backend.resolve_claude_launcher()

        self.assertEqual(launcher, ["node.exe", str(cli_script)])

    def test_missing_executable_has_install_guidance(self):
        with mock.patch.object(
            claude_backend.shutil,
            "which",
            return_value=None,
        ):
            with self.assertRaisesRegex(RuntimeError, "Install Claude Code"):
                claude_backend.resolve_claude_launcher()

    def test_validates_and_trims_worker_output(self):
        self.assertEqual(
            claude_backend.validate_worker_output("  {\"summary\":\"done\"}\n"),
            "{\"summary\":\"done\"}",
        )

    def test_rejects_empty_worker_output(self):
        with self.assertRaisesRegex(RuntimeError, "empty response"):
            claude_backend.validate_worker_output(" \n\t ")

    def test_rejects_startup_text(self):
        with self.assertRaisesRegex(RuntimeError, "startup text"):
            claude_backend.validate_worker_output(
                "Welcome to Claude Code — what would you like to work on?"
            )


if __name__ == "__main__":
    unittest.main()
