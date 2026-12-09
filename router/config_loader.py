"""Zero-dependency config loader supporting YAML with JSON mirror fallback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import yaml as _yaml  # type: ignore[import-untyped]
except ModuleNotFoundError:  # pragma: no cover - exercised in stdlib-only environments
    _yaml = None


class ConfigLoadError(ValueError):
    """Raised when a YAML or fallback JSON config file cannot be read or parsed."""


def load_structured_config(path: Path, *, label: str) -> Any:
    """Load YAML when PyYAML is available, or fall back to a sibling .json mirror."""
    if not path.exists():
        json_mirror = path.with_suffix(".json")
        if path.suffix.lower() in {".yaml", ".yml"} and json_mirror.is_file():
            return _load_json(json_mirror, label=label)
        raise FileNotFoundError(path)

    if path.suffix.lower() == ".json":
        return _load_json(path, label=label)

    if _yaml is not None:
        try:
            return _yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError:
            raise
        except _yaml.YAMLError as exc:
            raise ConfigLoadError(f"Invalid {label} YAML: {path}: {exc}") from exc

    json_mirror = path.with_suffix(".json")
    if json_mirror.is_file():
        return _load_json(json_mirror, label=label)

    raise ConfigLoadError(
        f"PyYAML is not installed and no JSON fallback exists for {path}. "
        "Install PyYAML (`pip install pyyaml`) or provide a .json config file."
    )


def _load_json(path: Path, *, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise
    except json.JSONDecodeError as exc:
        raise ConfigLoadError(f"Invalid {label} JSON: {path}: {exc}") from exc
