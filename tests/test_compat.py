from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.compat import (
    DATA_DIRECTORY_NAME,
    LEGACY_DATA_DIRECTORY_NAME,
    default_data_root,
    env_value,
    migrate_legacy_data,
)


class CompatibilityTests(unittest.TestCase):
    def test_new_environment_name_takes_precedence(self):
        with mock.patch.dict(
            os.environ,
            {
                "AUTO_ROUTER_CACHE_DISABLED": "false",
                "COPILOT_ROUTER_CACHE_DISABLED": "true",
            },
            clear=True,
        ):
            self.assertEqual(env_value("AUTO_ROUTER_CACHE_DISABLED"), "false")

    def test_legacy_environment_name_is_read_when_new_name_is_absent(self):
        with mock.patch.dict(
            os.environ,
            {"COPILOT_ROUTER_CACHE_DISABLED": "true"},
            clear=True,
        ):
            self.assertEqual(env_value("AUTO_ROUTER_CACHE_DISABLED"), "true")

    def test_default_data_root_uses_auto_router_name(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(
                default_data_root(Path(directory)),
                Path(directory) / DATA_DIRECTORY_NAME,
            )
            self.assertEqual(LEGACY_DATA_DIRECTORY_NAME, ".copilot-router")

    def test_migrates_legacy_state_without_overwriting_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "legacy"
            current = root / "current"
            (legacy / "cache").mkdir(parents=True)
            (legacy / "cache" / "entry.json").write_text(
                '{"cached":true}',
                encoding="utf-8",
            )
            (legacy / "telemetry.jsonl").write_text(
                '{"event":"legacy"}\n',
                encoding="utf-8",
            )
            (current / "cache").mkdir(parents=True)
            (current / "cache" / "entry.json").write_text(
                '{"cached":false}',
                encoding="utf-8",
            )

            report = migrate_legacy_data(legacy, current)

            self.assertEqual(report.copied_files, 1)
            self.assertEqual(report.skipped_files, 1)
            self.assertEqual(
                (current / "cache" / "entry.json").read_text(encoding="utf-8"),
                '{"cached":false}',
            )
            self.assertEqual(
                (current / "telemetry.jsonl").read_text(encoding="utf-8"),
                '{"event":"legacy"}\n',
            )
            self.assertTrue(legacy.exists())


if __name__ == "__main__":
    unittest.main()
