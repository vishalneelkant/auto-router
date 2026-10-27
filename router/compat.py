"""Shared auto-router naming and legacy-state compatibility helpers."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


LEGACY_DATA_DIRECTORY_NAME = ".copilot-router"
DATA_DIRECTORY_NAME = ".auto-router"
COPILOT_READ_TOOL_NAMES = frozenset({"view", "read_file", "readFile"})
UTF8_TEXT_KWARGS = {"text": True, "encoding": "utf-8", "errors": "replace"}


def configure_utf8_stdio() -> None:
    """Force UTF-8 on the standard streams; Windows defaults to a legacy code page."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def utf8_child_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment that makes child Python processes use UTF-8."""
    environment = dict(os.environ if base is None else base)
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    return environment


_MIGRATABLE_STATE_ENTRIES = ("cache", "telemetry.jsonl", "metrics.jsonl")


@dataclass(frozen=True, slots=True)
class DataMigrationReport:
    source: str
    destination: str
    copied_files: int
    skipped_files: int


def legacy_env_name(name: str) -> str | None:
    if not name.startswith("AUTO_ROUTER_"):
        return None
    return f"COPILOT_ROUTER_{name.removeprefix('AUTO_ROUTER_')}"


def env_value(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is not None:
        return value

    legacy_name = legacy_env_name(name)
    if legacy_name is None:
        return default
    return os.getenv(legacy_name, default)


def default_data_root(home: Path | None = None) -> Path:
    return (home or Path.home()) / DATA_DIRECTORY_NAME


def migrate_legacy_data(
    source_root: Path | None = None,
    destination_root: Path | None = None,
) -> DataMigrationReport:
    source = (source_root or Path.home() / LEGACY_DATA_DIRECTORY_NAME).expanduser()
    destination = (destination_root or default_data_root()).expanduser()
    if source.resolve(strict=False) == destination.resolve(strict=False):
        raise ValueError("Legacy and auto-router data directories must be different.")
    if not source.exists():
        return DataMigrationReport(str(source), str(destination), 0, 0)
    if not source.is_dir():
        raise ValueError(f"Legacy data path is not a directory: {source}")

    copied_files = 0
    skipped_files = 0
    for entry_name in _MIGRATABLE_STATE_ENTRIES:
        legacy_entry = source / entry_name
        if legacy_entry.is_symlink():
            skipped_files += 1
            continue
        if legacy_entry.is_file():
            source_files = (legacy_entry,)
        elif legacy_entry.is_dir():
            source_files = tuple(
                sorted(
                    (
                        path
                        for path in legacy_entry.rglob("*")
                        if path.is_file() and not path.is_symlink()
                    ),
                    key=lambda path: str(path).lower(),
                )
            )
            skipped_files += sum(
                1 for path in legacy_entry.rglob("*") if path.is_symlink()
            )
        else:
            continue

        for source_file in source_files:
            relative_path = source_file.relative_to(source)
            destination_file = destination / relative_path
            if destination_file.exists():
                skipped_files += 1
                continue
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            created = False
            try:
                with source_file.open("rb") as source_stream:
                    with destination_file.open("xb") as destination_stream:
                        created = True
                        shutil.copyfileobj(source_stream, destination_stream)
                shutil.copystat(source_file, destination_file)
            except FileExistsError:
                skipped_files += 1
            except OSError:
                if created:
                    try:
                        destination_file.unlink()
                    except FileNotFoundError:
                        pass
                raise
            else:
                copied_files += 1

    return DataMigrationReport(
        str(source),
        str(destination),
        copied_files,
        skipped_files,
    )


__all__ = [
    "DATA_DIRECTORY_NAME",
    "DataMigrationReport",
    "LEGACY_DATA_DIRECTORY_NAME",
    "default_data_root",
    "env_value",
    "legacy_env_name",
    "migrate_legacy_data",
]
