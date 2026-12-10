"""Cross-host installer for Auto Router."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Sequence

DEFAULT_REPO_SPEC = "vishalneelkant/auto-router"
DEFAULT_REPO_URL = "https://github.com/vishalneelkant/auto-router.git"
ALL_HOSTS = ("antigravity", "copilot", "claude", "codex")


def _build_antigravity_plugin_json(version: str) -> dict[str, object]:
    return {
        "name": "auto-router",
        "displayName": "Auto Router",
        "version": version,
        "description": (
            "Context-aware routing, large-file read guard, "
            "code-review-graph MCP server, and savings diagnostics."
        ),
        "author": {
            "name": "Vishal Neelkanth",
            "url": "https://github.com/vishalneelkant",
        },
        "homepage": "https://auto-router.in",
        "repository": "https://github.com/vishalneelkant/auto-router",
        "suggestedPrompts": [
            "Show me my Auto Router credit savings report for the last 7 days",
            "Use the quick-reader subagent to summarize a large file",
            "Explore codebase relationships with code-review-graph",
        ],
    }


def _copy_tree_filtered(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
    )


def _write_antigravity_agents(dst_agents: Path) -> None:
    dst_agents.mkdir(parents=True, exist_ok=True)
    agent_specs = (
        (
            "auto-router-quick-reader.md",
            "auto-router-quick-reader",
            "Read-only repository lookup and summarization for focused, low-risk questions. "
            "Best used when Auto Router recommends auto-router-quick-reader or for summarizing "
            "large files without loading them into the parent context.",
            "[read_file, run_command]",
            (
                "Follow the parent task using read-only repository lookup and summarization. "
                "Do not modify files or make changes. For large files (>350 lines), use "
                "targeted `read_file` calls with `StartLine` and `EndLine` (or `run_command` "
                "with `rg -n`) rather than unbounded full-file `read_file` calls. For "
                "full-file read handoffs, keep the summary within 256 tokens and cite useful "
                "line ranges (`path:Lstart-Lend`). Return concise findings, avoiding "
                "unnecessary context.\n"
            ),
        ),
        (
            "auto-router-standard-worker.md",
            "auto-router-standard-worker",
            "Bounded, low-risk implementation work with a clear scope and limited changes. "
            "Best used when Auto Router recommends auto-router-standard-worker.",
            "[read_file, edit_file, write_file, run_command, manage_task]",
            (
                "Follow the parent task with bounded, low-risk implementation. Keep changes "
                "within the requested scope, preserve existing behavior, and return concise "
                "results including relevant verification, avoiding unnecessary context.\n"
            ),
        ),
        (
            "auto-router-deep-investigator.md",
            "auto-router-deep-investigator",
            "Substantial, non-debugging analysis or implementation requiring deeper "
            "investigation. Not for security-sensitive or high-risk work.",
            "[read_file, edit_file, write_file, run_command, manage_task, search_web]",
            (
                "Follow the parent task for substantial, non-debugging analysis or "
                "implementation. Do not use this profile for security-sensitive or high-risk "
                "work. Return concise findings, key reasoning, and relevant verification "
                "while avoiding unnecessary context.\n"
            ),
        ),
    )
    for filename, name, description, tools, body in agent_specs:
        content = (
            "---\n"
            f"name: {name}\n"
            f"description: {description}\n"
            "subagent: true\n"
            "mainAgent: false\n"
            f"tools: {tools}\n"
            "---\n\n"
            f"{body}"
        )
        (dst_agents / filename).write_text(content, encoding="utf-8")


def _install_antigravity_skills(src_skills: Path, dst_skills: Path, plugin_dir: Path) -> None:
    dst_skills.mkdir(parents=True, exist_ok=True)
    for skill_name in ("bulk-reader", "bulk-writer", "router-gain"):
        src_file = src_skills / skill_name / "SKILL.md"
        if not src_file.is_file():
            continue
        target_dir = dst_skills / skill_name
        target_dir.mkdir(parents=True, exist_ok=True)
        text = src_file.read_text(encoding="utf-8")
        if skill_name == "router-gain":
            text = text.replace("./scripts/report.sh", str(plugin_dir / "scripts" / "report.sh"))
            text = text.replace(
                "Open `router/static/index.html`",
                f"Open `{plugin_dir / 'router' / 'static' / 'index.html'}`",
            )
            text = text.replace(
                "`config/model_pricing.yaml`",
                f"`{plugin_dir / 'config' / 'model_pricing.yaml'}`",
            )
        elif skill_name == "bulk-writer":
            text = text.replace(
                '"<plugin-root>/scripts/bulk_write.sh"',
                f'"{plugin_dir / "scripts" / "bulk_write.sh"}"',
            )
        (target_dir / "SKILL.md").write_text(text, encoding="utf-8")


def resolve_persistent_python() -> str:
    """Return a Python 3.10+ path that survives ephemeral uvx/pipx environments."""
    exe = Path(sys.executable)
    exe_str = str(exe)
    is_ephemeral = any(
        marker in exe_str for marker in ("/.cache/uv/", "\\uv\\cache\\", "/pipx/.cache/", "/tmp/")
    )
    if not is_ephemeral:
        return exe_str

    base_bin = Path(sys.base_prefix) / ("Scripts" if os.name == "nt" else "bin")
    candidates = [
        base_bin / ("python.exe" if os.name == "nt" else "python3"),
        base_bin / ("python3.exe" if os.name == "nt" else "python"),
        *(Path(p) for p in (shutil.which("python3"), shutil.which("python")) if p),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return exe_str


def _is_complete_source_dir(path: Path) -> bool:
    return (
        (path / "plugin.json").is_file()
        and (path / "router").is_dir()
        and (path / "workers").is_dir()
        and (path / "config").is_dir()
        and (path / "scripts").is_dir()
    )


def _find_share_bundle() -> Path | None:
    candidates = [
        Path(sys.prefix) / "share" / "auto-router",
        Path(__file__).resolve().parents[1] / "share" / "auto-router",
    ]
    for candidate in candidates:
        if (candidate / "plugin.json").is_file() and (candidate / "scripts").is_dir():
            return candidate
    return None


def resolve_source_root(
    explicit_source: str | None,
    home: Path,
    *,
    dry_run: bool = False,
) -> Path:
    """Locate a persistent source root with full plugin assets, materializing from wheel if needed."""
    if explicit_source:
        candidate = Path(explicit_source).expanduser().resolve()
        if _is_complete_source_dir(candidate):
            return candidate
        raise FileNotFoundError(f"Auto Router source directory is incomplete: {candidate}")

    pkg_root = Path(__file__).resolve().parents[1]
    if _is_complete_source_dir(pkg_root):
        return pkg_root

    share_bundle = _find_share_bundle()
    if share_bundle is None:
        raise FileNotFoundError(
            "Unable to locate Auto Router plugin assets. Pass --source-dir pointing to a repository checkout."
        )

    app_dir = home / ".auto-router" / "app"
    if dry_run:
        return app_dir

    app_dir.mkdir(parents=True, exist_ok=True)
    for item in share_bundle.iterdir():
        target = app_dir / item.name
        if item.is_dir():
            _copy_tree_filtered(item, target)
        else:
            shutil.copy2(item, target)
    for pkg_dir in ("router", "workers", "config"):
        src_pkg = pkg_root / pkg_dir
        if src_pkg.is_dir():
            _copy_tree_filtered(src_pkg, app_dir / pkg_dir)
    return app_dir


def install_antigravity(
    source_root: Path,
    home: Path,
    *,
    python_exe: str,
    dry_run: bool = False,
) -> dict[str, str]:
    plugin_dir = home / ".gemini" / "config" / "plugins" / "auto-router"
    if dry_run:
        return {"host": "antigravity", "status": "would_install", "detail": str(plugin_dir)}

    manifest = json.loads((source_root / "plugin.json").read_text(encoding="utf-8"))
    version = str(manifest.get("version", "0.3.6"))

    plugin_dir.mkdir(parents=True, exist_ok=True)
    for folder in ("router", "workers", "config", "scripts"):
        _copy_tree_filtered(source_root / folder, plugin_dir / folder)

    hooks_dir = plugin_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_root / "scripts" / "antigravity_hook.py", hooks_dir / "antigravity_hook.py")

    (plugin_dir / "plugin.json").write_text(
        json.dumps(_build_antigravity_plugin_json(version), indent=2) + "\n",
        encoding="utf-8",
    )

    path_sep = ";" if os.name == "nt" else ":"
    extra_bins = [
        str(home / ".local" / "bin"),
        str(Path(python_exe).resolve().parent),
        os.environ.get("PATH", ""),
    ]
    mcp_payload = {
        "mcpServers": {
            "auto-router-code-review-graph": {
                "command": python_exe,
                "args": [str(plugin_dir / "scripts" / "run_graph_server.py")],
                "env": {"PATH": path_sep.join(part for part in extra_bins if part)},
            },
            "auto-router-writer": {
                "command": python_exe,
                "args": [str(plugin_dir / "scripts" / "run_writer_server.py")],
                "env": {"PATH": path_sep.join(part for part in extra_bins if part)},
            },
        }
    }
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(mcp_payload, indent=2) + "\n",
        encoding="utf-8",
    )

    quoted_py = f'"{python_exe}"' if " " in python_exe else python_exe
    hooks_payload = {
        "auto-router": {
            "PreInvocation": [
                {
                    "type": "command",
                    "command": f"{quoted_py} ./hooks/antigravity_hook.py --event PreInvocation",
                    "timeout": 5,
                }
            ],
            "PreToolUse": [
                {
                    "matcher": "read_file",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{quoted_py} ./hooks/antigravity_hook.py --event PreToolUse",
                            "timeout": 15,
                        }
                    ],
                }
            ],
        }
    }
    (plugin_dir / "hooks.json").write_text(
        json.dumps(hooks_payload, indent=2) + "\n",
        encoding="utf-8",
    )

    _write_antigravity_agents(plugin_dir / "agents")
    _install_antigravity_skills(source_root / "skills", plugin_dir / "skills", plugin_dir)
    return {"host": "antigravity", "status": "installed", "detail": str(plugin_dir)}


def install_cli_shim(source_root: Path, home: Path, *, python_exe: str, dry_run: bool = False) -> Path:
    bin_dir = home / ".local" / "bin"
    cli_script = source_root / "router" / "cli.py"
    if os.name == "nt":
        shim = bin_dir / "auto-router.cmd"
        body = f'@echo off\r\n"{python_exe}" "{cli_script}" %*\r\n'
    else:
        shim = bin_dir / "auto-router"
        body = f'#!/usr/bin/env sh\nexec "{python_exe}" "{cli_script}" "$@"\n'
    if not dry_run:
        bin_dir.mkdir(parents=True, exist_ok=True)
        shim.write_text(body, encoding="utf-8")
        if os.name != "nt":
            shim.chmod(0o755)
    return shim


def _run_external(command: list[str], *, dry_run: bool) -> subprocess.CompletedProcess[str] | None:
    if dry_run:
        return None
    return subprocess.run(command, capture_output=True, text=True, check=False)


def detect_hosts(home: Path) -> list[str]:
    detected: list[str] = []
    if (home / ".gemini" / "config").is_dir():
        detected.append("antigravity")
    if shutil.which("copilot") or (home / ".copilot").is_dir():
        detected.append("copilot")
    if shutil.which("claude") or (home / ".claude").is_dir():
        detected.append("claude")
    if shutil.which("codex") or (home / ".codex").is_dir():
        detected.append("codex")
    return detected


def install_for_host(
    host: str,
    source_root: Path,
    home: Path,
    *,
    python_exe: str,
    repo_spec: str = DEFAULT_REPO_SPEC,
    repo_url: str = DEFAULT_REPO_URL,
    dry_run: bool = False,
) -> dict[str, str]:
    if host == "antigravity":
        return install_antigravity(source_root, home, python_exe=python_exe, dry_run=dry_run)

    if host == "copilot":
        exe = shutil.which("copilot")
        if not exe:
            return {"host": "copilot", "status": "skipped", "detail": "copilot CLI not found on PATH"}
        cmd = [exe, "plugin", "install", repo_spec]
        proc = _run_external(cmd, dry_run=dry_run)
        if dry_run:
            return {"host": "copilot", "status": "would_run", "detail": " ".join(cmd)}
        assert proc is not None
        if proc.returncode == 0:
            return {"host": "copilot", "status": "installed", "detail": repo_spec}
        return {"host": "copilot", "status": "failed", "detail": (proc.stderr or proc.stdout).strip()}

    if host == "claude":
        exe = shutil.which("claude")
        if not exe:
            return {"host": "claude", "status": "skipped", "detail": "claude CLI not found on PATH"}
        cmds = [
            [exe, "plugin", "marketplace", "add", repo_url],
            [exe, "plugin", "install", "auto-router@auto-router-marketplace", "--scope", "user"],
        ]
        if dry_run:
            return {"host": "claude", "status": "would_run", "detail": " && ".join(" ".join(c) for c in cmds)}
        for cmd in cmds:
            proc = _run_external(cmd, dry_run=False)
            assert proc is not None
            if proc.returncode != 0:
                return {"host": "claude", "status": "failed", "detail": (proc.stderr or proc.stdout).strip()}
        return {"host": "claude", "status": "installed", "detail": "auto-router@auto-router-marketplace"}

    if host == "codex":
        exe = shutil.which("codex")
        if not exe:
            return {
                "host": "codex",
                "status": "manual",
                "detail": f"Open /plugins in Codex desktop and add marketplace: {source_root}",
            }
        cmd = [exe, "plugin", "marketplace", "add", str(source_root)]
        proc = _run_external(cmd, dry_run=dry_run)
        if dry_run:
            return {"host": "codex", "status": "would_run", "detail": " ".join(cmd)}
        assert proc is not None
        if proc.returncode == 0:
            return {
                "host": "codex",
                "status": "installed",
                "detail": f"Marketplace added from {source_root}; install Auto Router in /plugins",
            }
        return {"host": "codex", "status": "failed", "detail": (proc.stderr or proc.stdout).strip()}

    raise ValueError(f"Unsupported host: {host}")


def run_install(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="auto-router install")
    parser.add_argument(
        "--host",
        action="append",
        choices=(*ALL_HOSTS, "all"),
        help="Target host(s) to configure; defaults to auto-detecting installed hosts.",
    )
    parser.add_argument("--source-dir", help="Local Auto Router repository directory.")
    parser.add_argument("--home", help="Override home directory (primarily for testing).")
    parser.add_argument("--dry-run", action="store_true", help="Report planned actions without writing.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    args = parser.parse_args(list(argv) if argv is not None else None)

    home = Path(args.home).expanduser().resolve() if args.home else Path.home()
    source_root = resolve_source_root(args.source_dir, home, dry_run=args.dry_run)
    python_exe = resolve_persistent_python()

    shim = install_cli_shim(source_root, home, python_exe=python_exe, dry_run=args.dry_run)

    requested = args.host or ["all"]
    if "all" in requested:
        targets = detect_hosts(home)
    else:
        targets = list(dict.fromkeys(requested))

    results = [
        install_for_host(host, source_root, home, python_exe=python_exe, dry_run=args.dry_run)
        for host in targets
    ]

    if args.json:
        print(json.dumps({"cli_shim": str(shim), "source_root": str(source_root), "hosts": results}, indent=2))
    else:
        print(f"Auto Router source: {source_root}")
        print(f"CLI command:        {shim}")
        if not results:
            print("No supported host directories/CLIs detected (pass --host antigravity|copilot|claude|codex).")
        for item in results:
            print(f"- {item['host']}: {item['status']} ({item['detail']})")

    return 1 if any(item["status"] == "failed" for item in results) else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run_install())
