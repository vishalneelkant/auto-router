"""Zero-friction diagnostics and auto-remediation (`auto-router doctor`)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from .compat import default_data_root, env_value
from .gain import (
    DEFAULT_PRICING_FILE,
    ReadResult,
    build_report,
    load_pricing,
    merge_events,
    metrics_path,
    read_events_with_stats,
)
from .graph_sync import (
    PACKAGE_SPEC,
    inspect_graph_state,
    install_git_hooks,
    sync_graph,
)
from .installer import (
    install_cli_shim,
    install_for_host,
    resolve_persistent_python,
    resolve_source_root,
)
from .registry import CapabilityRegistry
from .telemetry import telemetry_path


def _check(
    check_id: str,
    category: str,
    status: str,
    summary: str,
    *,
    detail: str = "",
    fix_hint: str | None = None,
    fixed: bool = False,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "category": category,
        "status": status,
        "summary": summary,
        "detail": detail,
        "fix_hint": fix_hint,
        "fixed": fixed,
        "metadata": metadata or {},
    }


def _check_runtime_and_configs(
    *,
    home: Path,
    source_root: Path | None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if sys.version_info >= (3, 10):
        checks.append(
            _check(
                "runtime.python",
                "Runtime & Config",
                "ok",
                f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
                detail=sys.executable,
            )
        )
    else:
        checks.append(
            _check(
                "runtime.python",
                "Runtime & Config",
                "fail",
                f"Python {sys.version_info.major}.{sys.version_info.minor} is below 3.10",
                fix_hint="Install Python 3.10 or newer.",
            )
        )

    shim_name = "auto-router.cmd" if os.name == "nt" else "auto-router"
    local_shim = home / ".local" / "bin" / shim_name
    which_shim = shutil.which("auto-router")
    if local_shim.is_file() or which_shim:
        checks.append(
            _check(
                "runtime.cli_shim",
                "Runtime & Config",
                "ok",
                "auto-router CLI command available",
                detail=str(local_shim if local_shim.is_file() else which_shim),
            )
        )
    else:
        checks.append(
            _check(
                "runtime.cli_shim",
                "Runtime & Config",
                "warn",
                "auto-router CLI shim not found on PATH or ~/.local/bin",
                fix_hint="Run `auto-router doctor --fix` or `auto-router install`.",
            )
        )

    try:
        registry = CapabilityRegistry.from_default()
        pricing = load_pricing(DEFAULT_PRICING_FILE)
        from workers.resolver import load_profiles

        profiles = load_profiles()
        checks.append(
            _check(
                "config.parity",
                "Runtime & Config",
                "ok",
                f"Loaded {len(registry.list())} capabilities, {len(pricing.models)} priced models, {len(profiles)} worker profiles",
                detail=f"Source root: {source_root}" if source_root else "",
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "config.parity",
                "Runtime & Config",
                "fail",
                f"Failed loading router configs: {exc}",
                fix_hint="Reinstall Auto Router or verify JSON/YAML files under config/ and workers/.",
            )
        )

    return checks


def _command_exists_on_disk(cmd: str | None) -> bool:
    if not cmd or not isinstance(cmd, str):
        return False
    candidate = Path(cmd)
    if candidate.is_file():
        return True
    return shutil.which(cmd) is not None


def _check_antigravity_host(home: Path, source_root: Path | None) -> dict[str, Any]:
    config_dir = home / ".gemini" / "config"
    plugin_dir = config_dir / "plugins" / "auto-router"
    if not config_dir.is_dir() and not plugin_dir.is_dir():
        return _check(
            "host.antigravity",
            "Host Auth & Hooks",
            "ok",
            "Antigravity not detected (skipped)",
        )

    if not plugin_dir.is_dir():
        return _check(
            "host.antigravity",
            "Host Auth & Hooks",
            "warn",
            "Antigravity config directory found, but auto-router plugin is not installed",
            fix_hint="Run `auto-router doctor --fix` or `auto-router install --host antigravity`.",
            metadata={"needs_reinstall": True},
        )

    missing_files = [
        rel
        for rel in ("plugin.json", "hooks.json", "mcp_config.json", "hooks/antigravity_hook.py")
        if not (plugin_dir / rel).is_file()
    ]
    if missing_files:
        return _check(
            "host.antigravity",
            "Host Auth & Hooks",
            "fail",
            f"Antigravity plugin missing required file(s): {', '.join(missing_files)}",
            detail=str(plugin_dir),
            fix_hint="Run `auto-router doctor --fix` to repair Antigravity plugin installation.",
            metadata={"needs_reinstall": True},
        )

    problems: list[str] = []
    warnings: list[str] = []
    needs_reinstall = False

    try:
        mcp_data = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
        servers = mcp_data.get("mcpServers", {})
        for server_name in ("auto-router-code-review-graph", "auto-router-writer"):
            if server_name not in servers:
                warnings.append(f"missing MCP entry `{server_name}`")
                needs_reinstall = True
                continue
            entry = servers[server_name]
            if not _command_exists_on_disk(entry.get("command")):
                problems.append(f"MCP `{server_name}` Python command not found: {entry.get('command')}")
                needs_reinstall = True
            for arg in entry.get("args") or []:
                if str(arg).endswith(".py") and not Path(str(arg)).is_file():
                    problems.append(f"MCP `{server_name}` script missing: {arg}")
                    needs_reinstall = True
    except (OSError, json.JSONDecodeError) as exc:
        problems.append(f"invalid mcp_config.json: {exc}")
        needs_reinstall = True

    try:
        hooks_data = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))
        ar_hooks = hooks_data.get("auto-router", {})
        for pre_item in ar_hooks.get("PreInvocation", []):
            cmd_line = str(pre_item.get("command", "")).strip()
            exe = cmd_line.strip('"').split(" ./hooks/")[0].strip('"')
            if not _command_exists_on_disk(exe):
                problems.append(f"hook interpreter not found: {exe}")
                needs_reinstall = True
    except (OSError, json.JSONDecodeError) as exc:
        problems.append(f"invalid hooks.json: {exc}")
        needs_reinstall = True

    if source_root is not None and (source_root / "plugin.json").is_file():
        try:
            installed_ver = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8")).get("version")
            source_ver = json.loads((source_root / "plugin.json").read_text(encoding="utf-8")).get("version")
            if installed_ver and source_ver and installed_ver != source_ver:
                warnings.append(f"installed version {installed_ver} != source version {source_ver}")
                needs_reinstall = True
        except (OSError, json.JSONDecodeError):
            pass

    if problems:
        return _check(
            "host.antigravity",
            "Host Auth & Hooks",
            "fail",
            f"Antigravity plugin wiring error: {'; '.join(problems)}",
            detail=str(plugin_dir),
            fix_hint="Run `auto-router doctor --fix` to repair Antigravity hooks and MCP paths.",
            metadata={"needs_reinstall": True},
        )
    if warnings:
        return _check(
            "host.antigravity",
            "Host Auth & Hooks",
            "warn",
            f"Antigravity plugin installed with warnings: {'; '.join(warnings)}",
            detail=str(plugin_dir),
            fix_hint="Run `auto-router doctor --fix` to refresh the installed Antigravity bundle.",
            metadata={"needs_reinstall": needs_reinstall},
        )
    return _check(
        "host.antigravity",
        "Host Auth & Hooks",
        "ok",
        "Antigravity hooks, agents, skills, and MCP configs valid",
        detail=str(plugin_dir),
    )


def _check_copilot_host(home: Path, source_root: Path | None) -> dict[str, Any]:
    from workers import resolver

    try:
        launcher = resolver.resolve_copilot_launcher()
        copilot_dir = home / ".copilot"
        manifest_ok = (
            source_root is None
            or (
                (source_root / "com.github.copilot" / "hooks" / "hooks.json").is_file()
                and (source_root / "mcp.json").is_file()
            )
        )
        if not manifest_ok:
            return _check(
                "host.copilot",
                "Host Auth & Hooks",
                "fail",
                "Copilot CLI found, but repository Copilot plugin manifests are incomplete",
                detail=launcher[0],
            )
        return _check(
            "host.copilot",
            "Host Auth & Hooks",
            "ok",
            "GitHub Copilot CLI executable resolved",
            detail=f"{launcher[0]}" + (f" (config: {copilot_dir})" if copilot_dir.is_dir() else ""),
        )
    except Exception as exc:
        if (home / ".copilot").is_dir():
            return _check(
                "host.copilot",
                "Host Auth & Hooks",
                "warn",
                f"~/.copilot exists, but Copilot CLI is not on PATH ({exc})",
                fix_hint="Install GitHub Copilot CLI and run `copilot login`.",
            )
        return _check(
            "host.copilot",
            "Host Auth & Hooks",
            "ok",
            "GitHub Copilot CLI not detected (optional host)",
        )


def _check_claude_host(home: Path, source_root: Path | None, *, probe_auth: bool) -> dict[str, Any]:
    from workers import claude_backend

    try:
        launcher = claude_backend.resolve_claude_launcher()
    except Exception:
        if (home / ".claude").is_dir():
            return _check(
                "host.claude",
                "Host Auth & Hooks",
                "warn",
                "~/.claude exists, but Claude Code CLI is not on PATH",
                fix_hint="Install Claude Code CLI and run `claude auth login`.",
            )
        return _check(
            "host.claude",
            "Host Auth & Hooks",
            "ok",
            "Claude Code CLI not detected (optional host)",
        )

    if source_root is not None:
        for rel in (".claude-plugin/plugin.json", "hooks/hooks.json", ".mcp.json"):
            if not (source_root / rel).is_file():
                return _check(
                    "host.claude",
                    "Host Auth & Hooks",
                    "fail",
                    f"Claude Code CLI found, but `{rel}` is missing from source root",
                    detail=launcher[0],
                )

    if not probe_auth:
        return _check(
            "host.claude",
            "Host Auth & Hooks",
            "ok",
            "Claude Code CLI executable resolved",
            detail=launcher[0],
        )

    try:
        proc = subprocess.run(
            [*launcher, "auth", "status"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        raw = proc.stdout.strip() or proc.stderr.strip()
        if raw.startswith("{"):
            parsed = json.loads(raw)
            if parsed.get("loggedIn") is True:
                return _check(
                    "host.claude",
                    "Host Auth & Hooks",
                    "ok",
                    "Claude Code CLI resolved and authenticated",
                    detail=launcher[0],
                )
            if parsed.get("loggedIn") is False:
                return _check(
                    "host.claude",
                    "Host Auth & Hooks",
                    "warn",
                    "Claude Code CLI is not logged in (`loggedIn: false`)",
                    detail=launcher[0],
                    fix_hint="Run `claude auth login` so Claude worker routes can execute.",
                )
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass

    return _check(
        "host.claude",
        "Host Auth & Hooks",
        "ok",
        "Claude Code CLI executable resolved (auth status unavailable)",
        detail=launcher[0],
    )


def _check_codex_host(home: Path, source_root: Path | None) -> dict[str, Any]:
    exe = shutil.which("codex")
    codex_dir = home / ".codex"
    if not exe and not codex_dir.is_dir():
        return _check(
            "host.codex",
            "Host Auth & Hooks",
            "ok",
            "Codex CLI/Desktop not detected (optional host)",
        )
    if source_root is not None:
        for rel in ("plugin.json", "hooks/codex-hooks.json", "skills/codex-onboarding/SKILL.md"):
            if not (source_root / rel).is_file():
                return _check(
                    "host.codex",
                    "Host Auth & Hooks",
                    "fail",
                    f"Codex detected, but `{rel}` is missing from source root",
                )
    return _check(
        "host.codex",
        "Host Auth & Hooks",
        "ok",
        "Codex plugin manifest and prompt hook present",
        detail=exe or str(codex_dir),
    )


def _check_graph_readiness(repo_root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    state = inspect_graph_state(repo_root, run_status_cmd=True)
    checks: list[dict[str, Any]] = []

    if state["runner_available"]:
        if state["legacy_cli"]:
            checks.append(
                _check(
                    "graph.runner",
                    "Graph Readiness",
                    "warn",
                    f"Older global `code-review-graph` binary found without `--json` status; expected {PACKAGE_SPEC}",
                    detail=" ".join(state["runner_prefix"] or []),
                    fix_hint=f"Upgrade with `pipx install --force {PACKAGE_SPEC}` or `uv tool install {PACKAGE_SPEC}`.",
                )
            )
        else:
            checks.append(
                _check(
                    "graph.runner",
                    "Graph Readiness",
                    "ok",
                    f"Graph runner available via {state['runner_kind']}",
                    detail=" ".join(state["runner_prefix"] or []),
                )
            )
    else:
        checks.append(
            _check(
                "graph.runner",
                "Graph Readiness",
                "warn",
                f"Neither `code-review-graph`, `uvx`, nor `pipx` found (requires {PACKAGE_SPEC})",
                fix_hint="Install `uv` (`https://docs.astral.sh/uv/`) or `pip install code-review-graph==2.3.9`.",
            )
        )

    g_status = state["graph_status"]
    crg = state.get("crg_status") or {}
    stats_detail = ""
    if crg:
        stats_detail = (
            f"{crg.get('nodes', '?')} nodes, {crg.get('edges', '?')} edges, "
            f"{crg.get('files', '?')} files"
        )
    if g_status == "fresh":
        checks.append(
            _check(
                "graph.repo_state",
                "Graph Readiness",
                "ok",
                "Repository knowledge graph is up to date",
                detail=stats_detail or state["db_path"],
                metadata=state,
            )
        )
    elif g_status in {"missing", "stale", "incomplete"}:
        checks.append(
            _check(
                "graph.repo_state",
                "Graph Readiness",
                "warn",
                f"Knowledge graph is {g_status}: {state['reason']}",
                detail=stats_detail or state["db_path"],
                fix_hint=f"Run `auto-router doctor --fix --repo {state['repo_root']}` or `auto-router graph sync --wait`.",
                metadata=state,
            )
        )
    else:
        checks.append(
            _check(
                "graph.repo_state",
                "Graph Readiness",
                "warn",
                state["reason"],
                metadata=state,
            )
        )

    return checks, state


def _check_pricing_and_telemetry(
    *,
    metrics_file: Path | None = None,
    telemetry_file: Path | None = None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    pricing = load_pricing(DEFAULT_PRICING_FILE)
    from workers.resolver import load_profiles

    profiles = load_profiles()
    unpriced_profile_models: list[str] = []
    if pricing.get(pricing.baseline_model) is None:
        unpriced_profile_models.append(f"baseline:{pricing.baseline_model}")
    for profile_name, profile in profiles.items():
        for entry in profile.get("models", []):
            model_name = entry.get("model")
            if isinstance(model_name, str) and pricing.get(model_name) is None:
                unpriced_profile_models.append(f"{profile_name}:{model_name}")

    if unpriced_profile_models:
        checks.append(
            _check(
                "pricing.catalog",
                "Pricing & Telemetry",
                "warn",
                f"Configured model(s) lack pricing rates: {', '.join(unpriced_profile_models)}",
                fix_hint="Add matching rates or aliases to `config/model_pricing.json` and `config/model_pricing.yaml`.",
            )
        )
    else:
        checks.append(
            _check(
                "pricing.catalog",
                "Pricing & Telemetry",
                "ok",
                f"All configured profile models priced against baseline `{pricing.baseline_model}`",
                detail=str(DEFAULT_PRICING_FILE),
            )
        )

    m_path = metrics_file or metrics_path()
    t_path = telemetry_file or telemetry_path()
    if not m_path.is_file() and not t_path.is_file():
        checks.append(
            _check(
                "pricing.telemetry",
                "Pricing & Telemetry",
                "ok",
                "No local metrics/telemetry history yet (empty state)",
                detail=f"{m_path}, {t_path}",
            )
        )
        return checks

    m_res = read_events_with_stats(m_path) if m_path.is_file() else ReadResult([], 0, 0)
    t_res = read_events_with_stats(t_path) if t_path.is_file() else ReadResult([], 0, 0)
    merged = merge_events(m_res.events, t_res.events)
    report = build_report(
        merged,
        source_file=m_path if m_path.is_file() else t_path,
        read_result=ReadResult(
            merged,
            m_res.non_empty_lines + t_res.non_empty_lines,
            m_res.malformed_lines + t_res.malformed_lines,
        ),
        pricing=pricing,
    )
    unpriced_history = report.get("credits", {}).get("unpriced_models") or []
    missing_pricing = int(report.get("credits", {}).get("records_missing_model_pricing") or 0)
    if unpriced_history:
        checks.append(
            _check(
                "pricing.telemetry",
                "Pricing & Telemetry",
                "warn",
                f"{missing_pricing} logged record(s) excluded due to unpriced model(s): {', '.join(unpriced_history)}",
                fix_hint="Add verified rates/aliases in `config/model_pricing.json` and `.yaml` so `--gains` reflects these runs.",
            )
        )
    else:
        checks.append(
            _check(
                "pricing.telemetry",
                "Pricing & Telemetry",
                "ok",
                f"Local metrics/telemetry priced cleanly ({report['tokens']['records']} token records)",
                detail=str(m_path if m_path.is_file() else t_path),
            )
        )
    return checks


def run_doctor(
    *,
    repo_root: str | Path = ".",
    home: Path | None = None,
    source_dir: str | None = None,
    fix: bool = False,
    install_hooks: bool = False,
    probe_auth: bool = True,
    metrics_file: Path | None = None,
    telemetry_file: Path | None = None,
) -> dict[str, Any]:
    """Run all Auto Router diagnostic checks and optional deterministic fixes."""
    resolved_home = (home or Path.home()).expanduser().resolve()
    resolved_repo = Path(repo_root).expanduser().resolve()

    source_root: Path | None = None
    try:
        source_root = resolve_source_root(source_dir, resolved_home, dry_run=True)
    except FileNotFoundError:
        source_root = None

    fixes_applied: list[dict[str, Any]] = []
    if fix:
        # 1. Refresh CLI shim + Antigravity bundle if Antigravity config directory exists or is broken.
        if source_root is not None:
            python_exe = resolve_persistent_python()
            shim_name = "auto-router.cmd" if os.name == "nt" else "auto-router"
            if not (resolved_home / ".local" / "bin" / shim_name).is_file():
                try:
                    real_source = resolve_source_root(source_dir, resolved_home, dry_run=False)
                    shim = install_cli_shim(real_source, resolved_home, python_exe=python_exe)
                    fixes_applied.append({"action": "install_cli_shim", "status": "fixed", "detail": str(shim)})
                except Exception as exc:
                    fixes_applied.append({"action": "install_cli_shim", "status": "failed", "detail": str(exc)})

            ag_pre = _check_antigravity_host(resolved_home, source_root)
            if ag_pre["metadata"].get("needs_reinstall"):
                try:
                    real_source = resolve_source_root(source_dir, resolved_home, dry_run=False)
                    res = install_for_host("antigravity", real_source, resolved_home, python_exe=python_exe)
                    fixes_applied.append({"action": "repair_antigravity", **res})
                except Exception as exc:
                    fixes_applied.append({"action": "repair_antigravity", "status": "failed", "detail": str(exc)})

        # 2. Sync repository knowledge graph if missing or stale.
        g_state = inspect_graph_state(resolved_repo)
        if g_state["runner_available"] and g_state["graph_status"] in {"missing", "stale", "incomplete"}:
            sync_res = sync_graph(resolved_repo, wait=True)
            fixes_applied.append({**sync_res, "action": "sync_graph", "graph_action": sync_res.get("action")})

    if install_hooks:
        try:
            hook_res = install_git_hooks(resolved_repo)
            fixes_applied.append({"action": "install_git_hooks", "status": "installed", **hook_res})
        except ValueError as exc:
            fixes_applied.append({"action": "install_git_hooks", "status": "failed", "detail": str(exc)})

    checks: list[dict[str, Any]] = []
    checks.extend(_check_runtime_and_configs(home=resolved_home, source_root=source_root))
    checks.append(_check_antigravity_host(resolved_home, source_root))
    checks.append(_check_copilot_host(resolved_home, source_root))
    checks.append(_check_claude_host(resolved_home, source_root, probe_auth=probe_auth))
    checks.append(_check_codex_host(resolved_home, source_root))
    graph_checks, _ = _check_graph_readiness(resolved_repo)
    checks.extend(graph_checks)
    checks.extend(_check_pricing_and_telemetry(metrics_file=metrics_file, telemetry_file=telemetry_file))

    counts = {
        "ok": sum(1 for c in checks if c["status"] == "ok"),
        "warn": sum(1 for c in checks if c["status"] == "warn"),
        "fail": sum(1 for c in checks if c["status"] == "fail"),
    }
    overall = "fail" if counts["fail"] else ("warn" if counts["warn"] else "ok")
    return {
        "overall": overall,
        "counts": counts,
        "repo_root": str(resolved_repo),
        "data_root": str(default_data_root()),
        "checks": checks,
        "fixes_applied": fixes_applied,
    }


def print_doctor_report(report: dict[str, Any]) -> None:
    print("Auto Router Doctor")
    print("==================")
    print(f"Repo: {report['repo_root']}")
    print()

    current_cat: str | None = None
    badges = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]"}
    for item in report["checks"]:
        if item["category"] != current_cat:
            current_cat = item["category"]
            print(current_cat)
            print("-" * len(current_cat))
        print(f"  {badges.get(item['status'], '[?]')} {item['id']}: {item['summary']}")
        if item.get("detail"):
            print(f"         detail: {item['detail']}")
        if item.get("fix_hint") and item["status"] != "ok":
            print(f"         fix:    {item['fix_hint']}")

    if report.get("fixes_applied"):
        print()
        print("Fixes Applied")
        print("-------------")
        for fix_item in report["fixes_applied"]:
            print(f"  - {fix_item.get('action')}: {fix_item.get('status')} ({fix_item.get('detail', '')})")

    c = report["counts"]
    print()
    print(f"Summary: {c['ok']} ok, {c['warn']} warn, {c['fail']} fail (overall={report['overall']})")


def run_doctor_command(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="auto-router doctor")
    parser.add_argument("--repo", default=".", help="Target repository path (defaults to cwd).")
    parser.add_argument("--home", help="Override home directory (primarily for testing).")
    parser.add_argument("--source-dir", help="Local Auto Router source directory.")
    parser.add_argument("--fix", action="store_true", help="Apply safe deterministic fixes (repair host wiring, sync graph).")
    parser.add_argument("--install-git-hooks", action="store_true", help="Install chained post-commit/post-merge graph sync hooks.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero on warnings as well as failures.")
    parser.add_argument("--no-auth-probe", action="store_true", help="Skip external CLI auth status checks.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    ns = parser.parse_args(list(argv) if argv is not None else None)

    report = run_doctor(
        repo_root=ns.repo,
        home=Path(ns.home) if ns.home else None,
        source_dir=ns.source_dir,
        fix=bool(ns.fix),
        install_hooks=bool(ns.install_git_hooks),
        probe_auth=not bool(ns.no_auth_probe),
    )
    if ns.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_doctor_report(report)

    if report["counts"]["fail"] > 0:
        return 1
    if ns.strict and report["counts"]["warn"] > 0:
        return 1
    return 0
