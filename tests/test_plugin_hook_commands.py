import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PluginHookCommandTests(unittest.TestCase):
    def test_declared_hooks_run_from_a_spaced_plugin_path_without_workers(self):
        hooks = json.loads(
            (ROOT / "com.github.copilot" / "hooks" / "hooks.json").read_text(
                encoding="utf-8"
            )
        )["hooks"]
        if os.name == "nt":
            shell_key = "powershell"
            shell = shutil.which("pwsh") or shutil.which("powershell")
            shell_args = ["-NoProfile", "-NonInteractive", "-Command"]
        else:
            shell_key = "bash"
            shell = shutil.which("bash")
            shell_args = ["--noprofile", "--norc", "-c"]
        self.assertIsNotNone(shell, f"Required {shell_key} shell is unavailable")

        with tempfile.TemporaryDirectory(prefix="auto router hooks ") as directory:
            temporary = Path(directory)
            plugin = temporary / "plugin with spaces"
            for name in ("scripts", "router", "workers", "config"):
                shutil.copytree(
                    ROOT / name,
                    plugin / name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
            guard = temporary / "guard"
            guard.mkdir()
            attempted = temporary / "worker-attempted"
            active = temporary / "guard-active"
            (guard / "sitecustomize.py").write_text(
                "import os, sys\n"
                "from pathlib import Path\n"
                "Path(os.environ['HOOK_GUARD_ACTIVE']).touch()\n"
                "def reject_subprocess(event, args):\n"
                "    if event in ('subprocess.Popen', 'os.system', 'os.posix_spawn'):\n"
                "        Path(os.environ['HOOK_WORKER_ATTEMPTED']).touch()\n"
                "        raise RuntimeError('Worker execution forbidden in hook smoke test')\n"
                "sys.addaudithook(reject_subprocess)\n",
                encoding="utf-8",
            )
            environment = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith(("AUTO_ROUTER_", "COPILOT_ROUTER_"))
            }
            environment.update(
                {
                    "AUTO_ROUTER_DATA_DIR": str(temporary / "data"),
                    "AUTO_ROUTER_AUTO_SELECTION_ENABLED": "true",
                    "AUTO_ROUTER_BULK_WRITER_ENABLED": "false",
                    "PYTHONPATH": str(guard),
                    "PYTHONUTF8": "1",
                    "HOOK_WORKER_ATTEMPTED": str(attempted),
                    "HOOK_GUARD_ACTIVE": str(active),
                    "PATH": str(Path(sys.executable).parent)
                    + os.pathsep
                    + os.environ.get("PATH", ""),
                }
            )
            prompt = "Summarize the README."
            cases = (
                (
                    "userPromptTransformed",
                    {"prompt": prompt, "sessionId": "spaced-path-smoke"},
                    "modifiedTransformedPrompt",
                ),
                (
                    "preToolUse",
                    {
                        "toolName": "view",
                        "toolArgs": {
                            "path": str(plugin / "router" / "selection.py"),
                            "view_range": [1, 5],
                        },
                    },
                    "permissionDecision",
                ),
            )
            for event_name, event, output_key in cases:
                with self.subTest(event=event_name, shell=shell_key):
                    hook = hooks[event_name][0]
                    command = hook[shell_key].replace("${PLUGIN_ROOT}", str(plugin))
                    child_environment = dict(environment)
                    child_environment.update(
                        {
                            key: value.replace("${PLUGIN_ROOT}", str(plugin))
                            for key, value in hook.get("env", {}).items()
                        }
                    )
                    active.unlink(missing_ok=True)
                    result = subprocess.run(
                        [shell, *shell_args, command],
                        input=json.dumps(event),
                        text=True,
                        encoding="utf-8",
                        capture_output=True,
                        cwd=temporary,
                        env=child_environment,
                        timeout=20,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(active.exists(), "No-worker guard was not loaded")
                    self.assertFalse(attempted.exists(), "Hook attempted worker execution")
                    self.assertEqual(result.stderr.strip(), "")
                    output = json.loads(result.stdout)
                    self.assertEqual(set(output), {output_key})
                    if event_name == "userPromptTransformed":
                        self.assertTrue(output[output_key].startswith(prompt))
                        self.assertIn(
                            "Auto Router profile recommendation:", output[output_key]
                        )
                    else:
                        self.assertEqual(output[output_key], "allow")


if __name__ == "__main__":
    unittest.main()
