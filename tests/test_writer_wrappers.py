import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class WriterWrapperTests(unittest.TestCase):
    def test_native_wrapper_keeps_new_targets_separate_from_existing_references(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plugin = root / "plugin"
            (plugin / "scripts").mkdir(parents=True)
            (plugin / "router").mkdir()
            (plugin / "router" / "cli.py").write_text(
                "import json,sys\nprint(json.dumps(sys.argv[1:]))\n",
                encoding="utf-8",
            )
            repository = root / "project with spaces"
            repository.mkdir()
            reference = repository / "reference.py"
            reference.write_text("VALUE = 1\n", encoding="utf-8")
            suffix = ".ps1" if os.name == "nt" else ".sh"
            wrapper = plugin / "scripts" / f"bulk_write{suffix}"
            shutil.copyfile(ROOT / "scripts" / wrapper.name, wrapper)
            command = (
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
                if os.name == "nt" else ["bash"]
            )
            completed = subprocess.run(
                command + [
                    str(wrapper), "--question", "Generate repetitive boilerplate",
                    "--paths", "reference.py", "--targets", "first.py", "second.py",
                    "--worker-backend", "claude_code_cli",
                    "--parent-model", "parent-model", "--cwd", str(repository),
                    "--request-id", "writer-fixture",
                ],
                cwd=root, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            arguments = json.loads(completed.stdout)
            self.assertEqual(arguments[0], "execute")
            self.assertEqual(
                arguments[arguments.index("--expected-output") + 1], "candidate_batch"
            )
            self.assertEqual(
                arguments[arguments.index("--targets") + 1:arguments.index("--targets") + 3],
                ["first.py", "second.py"],
            )
            self.assertEqual(
                Path(arguments[arguments.index("--cwd") + 1]), repository
            )
            self.assertEqual(
                arguments[arguments.index("--worker-backend") + 1], "claude_code_cli"
            )
            self.assertEqual(arguments[arguments.index("--parent-model") + 1], "parent-model")
            self.assertEqual(arguments[arguments.index("--request-id") + 1], "writer-fixture")
            self.assertFalse((repository / "first.py").exists())
            self.assertFalse((repository / "second.py").exists())
