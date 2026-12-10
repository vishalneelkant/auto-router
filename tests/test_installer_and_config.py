import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from router import config_loader, dispatcher, installer  # noqa: E402
from router.gain import DEFAULT_PRICING_FILE, load_pricing  # noqa: E402
from router.registry import CapabilityRegistry  # noqa: E402
from workers.resolver import load_profiles  # noqa: E402


class ConfigParityAndFallbackTests(unittest.TestCase):
    def test_json_mirrors_match_yaml_sources(self):
        pairs = (
            ("config/capabilities.yaml", "config/capabilities.json"),
            ("config/model_pricing.yaml", "config/model_pricing.json"),
            ("workers/profiles.yaml", "workers/profiles.json"),
        )
        for yaml_rel, json_rel in pairs:
            with self.subTest(yaml=yaml_rel):
                yaml_data = yaml.safe_load((ROOT / yaml_rel).read_text(encoding="utf-8"))
                json_data = json.loads((ROOT / json_rel).read_text(encoding="utf-8"))
                self.assertEqual(yaml_data, json_data)

    def test_registry_pricing_and_profiles_load_without_pyyaml(self):
        with mock.patch.object(config_loader, "_yaml", None):
            registry = CapabilityRegistry.from_default()
            pricing = load_pricing(DEFAULT_PRICING_FILE)
            profiles = load_profiles()

        self.assertIn("bulk-reader", [cap.name for cap in registry.list()])
        self.assertGreaterEqual(len(pricing.models), 1)
        self.assertIn("bulk-reader", profiles)
        self.assertIn("bulk-writer", profiles)


class InstallerTests(unittest.TestCase):
    def test_antigravity_install_into_temp_home_and_cli_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            (fake_home / ".gemini" / "config").mkdir(parents=True)

            with mock.patch("router.installer.shutil.which", return_value=None):
                self.assertEqual(installer.detect_hosts(fake_home), ["antigravity"])

            rc = dispatcher.main(
                [
                    "install",
                    "--host",
                    "antigravity",
                    "--source-dir",
                    str(ROOT),
                    "--home",
                    str(fake_home),
                ]
            )
            self.assertEqual(rc, 0)

            plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "auto-router"
            self.assertTrue((plugin_dir / "plugin.json").is_file())
            self.assertTrue((plugin_dir / "mcp_config.json").is_file())
            self.assertTrue((plugin_dir / "hooks.json").is_file())
            self.assertTrue((plugin_dir / "hooks" / "antigravity_hook.py").is_file())
            self.assertTrue((plugin_dir / "agents" / "auto-router-quick-reader.md").is_file())
            self.assertTrue((plugin_dir / "skills" / "bulk-reader" / "SKILL.md").is_file())

            plugin_meta = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(plugin_meta["name"], "auto-router")
            mcp_meta = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertIn("auto-router-code-review-graph", mcp_meta["mcpServers"])
            self.assertIn("auto-router-writer", mcp_meta["mcpServers"])

    def test_resolve_source_root_materializes_from_share_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_prefix = root / "prefix"
            share = fake_prefix / "share" / "auto-router"
            (share / "scripts").mkdir(parents=True)
            (share / "plugin.json").write_text('{"name":"auto-router","version":"0.3.5"}', encoding="utf-8")
            (share / "scripts" / "antigravity_hook.py").write_text("# hook", encoding="utf-8")

            fake_pkg_root = root / "site_packages"
            for folder in ("router", "workers", "config"):
                (fake_pkg_root / folder).mkdir(parents=True)
            fake_installer_file = fake_pkg_root / "router" / "installer.py"
            fake_installer_file.write_text("# stub", encoding="utf-8")

            with (
                mock.patch.object(installer, "__file__", str(fake_installer_file)),
                mock.patch.object(installer.sys, "prefix", str(fake_prefix)),
            ):
                resolved = installer.resolve_source_root(None, fake_home)

            self.assertEqual(resolved, fake_home / ".auto-router" / "app")
            self.assertTrue((resolved / "plugin.json").is_file())
            self.assertTrue((resolved / "scripts" / "antigravity_hook.py").is_file())
            self.assertTrue((resolved / "router").is_dir())
