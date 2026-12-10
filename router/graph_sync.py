"""Staleness detection and lock-guarded incremental sync for code-review-graph."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

from .compat import default_data_root, env_value
from .telemetry import record_event

PACKAGE_SPEC = "code-review-graph==2.3.9"
AUTO_SYNC_ENV = "AUTO_ROUTER_AUTO_GRAPH_SYNC"
COOLDOWN_ENV = "AUTO_ROUTER_GRAPH_SYNC_COOLDOWN_SECONDS"
DEFAULT_COOLDOWN_SECONDS = 300
STALE_LOCK_SECONDS = 1800

_GIT_HOOK_BEGIN = "# >>> auto-router-graph-sync >>>"
_GIT_HOOK_END = "# <<< auto-router-graph-sync <<<"


def auto_graph_sync_enabled() -> bool:
    raw = env_value(AUTO_SYNC_ENV)
    if raw is None:
        return True
    normalized = raw.strip().lower()
    if normalized in {"0", "false", "no", "off"}:
        return False
    return True


def configured_cooldown_seconds() -> int:
    raw = env_value(COOLDOWN_ENV)
    if not raw:
        return DEFAULT_COOLDOWN_SECONDS
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_COOLDOWN_SECONDS


def _parse_semver(text: str) -> tuple[int, ...] | None:
    for token in text.split():
        cleaned = token.strip().lstrip("v")
        parts = cleaned.split(".")
        if len(parts) >= 2 and all(part.isdigit() for part in parts[:3]):
            return tuple(int(part) for part in parts[:3])
    return None


def _binary_version_ok(binary: str, min_version: tuple[int, ...]) -> bool:
    try:
        proc = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        ver = _parse_semver(f"{proc.stdout} {proc.stderr}")
        if ver is not None:
            return ver >= min_version
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def resolve_graph_prefix() -> tuple[list[str], str] | None:
    """Resolve the base launcher command and kind for code-review-graph."""
    pinned_ver = _parse_semver(PACKAGE_SPEC.split("==", 1)[1]) or (2, 3, 9)
    installed = shutil.which("code-review-graph")
    uvx = shutil.which("uvx")
    pipx = shutil.which("pipx")
    if installed:
        if _binary_version_ok(installed, pinned_ver) or (not uvx and not pipx):
            return [installed], "binary"
    if uvx:
        return [uvx, PACKAGE_SPEC], "uvx"
    if pipx:
        return [pipx, "run", PACKAGE_SPEC], "pipx"
    return None


def _sync_root() -> Path:
    return default_data_root() / "graph_sync"


def _repo_key(repo_root: Path) -> str:
    return hashlib.sha256(str(repo_root.resolve()).encode("utf-8")).hexdigest()[:16]


def _state_file(repo_root: Path) -> Path:
    return _sync_root() / f"{_repo_key(repo_root)}.state.json"


def _lock_file(repo_root: Path) -> Path:
    return _sync_root() / f"{_repo_key(repo_root)}.lock"


def _log_file(repo_root: Path) -> Path:
    return default_data_root() / "logs" / f"graph-sync-{_repo_key(repo_root)}.log"


def _read_json_safe(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _git_command(repo_root: Path, *args: str, timeout: float = 2.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def git_repo_info(path: str | Path) -> dict[str, Any]:
    """Return lightweight git root, HEAD SHA, and dirty working-tree digest."""
    target = Path(path).expanduser()
    if target.is_file():
        target = target.parent
    if not target.exists():
        return {"is_git": False, "repo_root": str(target), "head": None, "dirty": False, "dirty_digest": None}

    rc, top = _git_command(target, "rev-parse", "--show-toplevel")
    if rc != 0 or not top:
        resolved = target.resolve()
        return {"is_git": False, "repo_root": str(resolved), "head": None, "dirty": False, "dirty_digest": None}

    root = Path(top).resolve()
    _, head = _git_command(root, "rev-parse", "HEAD")
    rc_status, porcelain = _git_command(root, "status", "--porcelain")
    # Ignore .code-review-graph internals when computing staleness dirtiness.
    relevant_lines = [
        line for line in porcelain.splitlines()
        if line.strip() and ".code-review-graph/" not in line and ".code-review-graph\\" not in line
    ]
    dirty = rc_status == 0 and bool(relevant_lines)
    dirty_digest = hashlib.sha256("\n".join(sorted(relevant_lines)).encode("utf-8")).hexdigest()[:16] if dirty else ""
    return {
        "is_git": True,
        "repo_root": str(root),
        "head": head or None,
        "dirty": dirty,
        "dirty_digest": dirty_digest,
    }


def _query_crg_status(prefix: list[str], repo_root: Path) -> tuple[dict[str, Any] | None, bool, str]:
    try:
        proc = subprocess.run(
            [*prefix, "status", "--repo", str(repo_root), "--json"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, False, str(exc)

    combined = f"{proc.stdout}\n{proc.stderr}"
    if "unrecognized arguments: --json" in combined:
        return None, True, "Installed code-review-graph binary is older and lacks `--json` status."

    for line in reversed(proc.stdout.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    return parsed, False, ""
            except json.JSONDecodeError:
                pass
    if proc.returncode != 0:
        return None, False, (proc.stderr or proc.stdout).strip()
    return None, False, ""


def inspect_graph_state(repo_root: str | Path, *, run_status_cmd: bool = False) -> dict[str, Any]:
    """Inspect graph DB presence, git commit currency, and runner availability."""
    git_info = git_repo_info(repo_root)
    root = Path(git_info["repo_root"])
    db_path = root / ".code-review-graph" / "graph.db"
    db_exists = db_path.is_file()
    state = _read_json_safe(_state_file(root))

    resolved = resolve_graph_prefix()
    prefix = resolved[0] if resolved else None
    runner_kind = resolved[1] if resolved else None

    crg_status: dict[str, Any] | None = None
    legacy_cli = False
    status_error = ""
    if run_status_cmd and db_exists and prefix is not None:
        crg_status, legacy_cli, status_error = _query_crg_status(prefix, root)

    built_commit = (
        (crg_status or {}).get("built_at_commit")
        or state.get("last_synced_sha")
    )
    head = git_info.get("head")
    dirty = bool(git_info.get("dirty"))
    dirty_digest = str(git_info.get("dirty_digest") or "")

    if not db_exists:
        graph_status = "missing"
        reason = ".code-review-graph/graph.db has not been built yet."
    elif crg_status and crg_status.get("build_incomplete"):
        graph_status = "incomplete"
        reason = "Previous code-review-graph build did not complete."
    elif head and built_commit and head != built_commit:
        graph_status = "stale"
        reason = f"HEAD ({head[:8]}) differs from last indexed commit ({str(built_commit)[:8]})."
    elif head and not built_commit:
        graph_status = "stale"
        reason = "No indexed commit recorded for existing graph.db; incremental sync recommended."
    elif dirty and dirty_digest != str(state.get("last_dirty_digest") or ""):
        graph_status = "stale"
        reason = "Working tree has uncommitted changes since last graph sync."
    else:
        graph_status = "fresh"
        reason = "Graph index matches current repository state."

    return {
        "repo_root": str(root),
        "is_git": git_info["is_git"],
        "head": head,
        "dirty": dirty,
        "db_path": str(db_path),
        "db_exists": db_exists,
        "runner_available": prefix is not None,
        "runner_kind": runner_kind,
        "runner_prefix": prefix,
        "legacy_cli": legacy_cli,
        "status_error": status_error,
        "graph_status": graph_status,
        "reason": reason,
        "built_at_commit": built_commit,
        "crg_status": crg_status,
        "last_synced_at": state.get("last_synced_at"),
        "last_attempt_at": state.get("last_attempt_at"),
        "last_action": state.get("last_action"),
        "last_error": state.get("last_error"),
    }


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _acquire_lock(lock_path: Path) -> bool:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "started_at": time.time()}, handle)
            return True
        except FileExistsError:
            info = _read_json_safe(lock_path)
            age = time.time() - float(info.get("started_at", 0) or 0)
            pid = int(info.get("pid", 0) or 0)
            if age > STALE_LOCK_SECONDS or (pid and not _pid_alive(pid)):
                lock_path.unlink(missing_ok=True)
                continue
            return False
        except OSError:
            return False
    return False


def _release_lock(lock_path: Path) -> None:
    try:
        info = _read_json_safe(lock_path)
        if not info or info.get("pid") == os.getpid():
            lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _within_cooldown(state: MappingLike, cooldown_seconds: int) -> bool:
    if cooldown_seconds <= 0:
        return False
    last_epoch = float(state.get("last_attempt_epoch") or 0)
    if last_epoch <= 0:
        return False
    return (time.time() - last_epoch) < cooldown_seconds


MappingLike = dict[str, Any]


def sync_graph(
    repo_root: str | Path,
    *,
    wait: bool = False,
    force_build: bool = False,
    respect_cooldown: bool = False,
    cooldown_seconds: int | None = None,
    fast_git_check: bool = False,
) -> dict[str, Any]:
    """Build or incrementally update `.code-review-graph/graph.db` when missing or stale."""
    if fast_git_check and not wait:
        root_found, head = _fast_git_head(Path(repo_root))
        root = root_found or Path(repo_root).resolve()
        resolved = resolve_graph_prefix()
        if not resolved:
            return {
                "status": "unavailable",
                "repo_root": str(root),
                "detail": f"Neither `code-review-graph`, `uvx`, nor `pipx` is available (requires {PACKAGE_SPEC}).",
            }
        db_exists = (root / ".code-review-graph" / "graph.db").is_file()
        state_existing = _read_json_safe(_state_file(root))
        if not force_build and db_exists and head and state_existing.get("last_synced_sha") == head:
            return {"status": "fresh", "action": "noop", "repo_root": str(root)}
        info = {
            "repo_root": str(root),
            "runner_available": True,
            "runner_prefix": resolved[0],
            "graph_status": "missing" if (force_build or not db_exists) else "stale",
        }
    else:
        info = inspect_graph_state(repo_root)
    root = Path(info["repo_root"])
    if not info["runner_available"] or not info["runner_prefix"]:
        return {
            "status": "unavailable",
            "repo_root": str(root),
            "detail": f"Neither `code-review-graph`, `uvx`, nor `pipx` is available (requires {PACKAGE_SPEC}).",
        }

    if not force_build and info["graph_status"] == "fresh":
        return {"status": "fresh", "action": "noop", "repo_root": str(root)}

    action = "build" if (force_build or info["graph_status"] in {"missing", "incomplete"}) else "update"
    state_path = _state_file(root)
    state = _read_json_safe(state_path)
    effective_cooldown = configured_cooldown_seconds() if cooldown_seconds is None else cooldown_seconds
    if respect_cooldown and _within_cooldown(state, effective_cooldown):
        return {
            "status": "cooldown_skipped",
            "action": action,
            "repo_root": str(root),
        }

    if not wait:
        lock_path = _lock_file(root)
        if lock_path.exists():
            lock_info = _read_json_safe(lock_path)
            age = time.time() - float(lock_info.get("started_at", 0) or 0)
            pid = int(lock_info.get("pid", 0) or 0)
            if age <= STALE_LOCK_SECONDS and (not pid or _pid_alive(pid)):
                return {"status": "already_running", "action": action, "repo_root": str(root)}

        state["last_attempt_epoch"] = time.time()
        state["last_attempt_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        _write_json_atomic(state_path, state)

        log_path = _log_file(root)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            "-m",
            "router.graph_sync",
            "sync",
            "--repo",
            str(root),
            "--wait",
            "--quiet",
        ]
        if force_build:
            cmd.append("--build")
        plugin_root = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        existing_py = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{plugin_root}{os.pathsep}{existing_py}" if existing_py else str(plugin_root)
        )
        popen_kwargs: dict[str, Any] = {
            "cwd": str(root),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        with log_path.open("a", encoding="utf-8") as log_handle:
            popen_kwargs["stdout"] = log_handle
            popen_kwargs["stderr"] = log_handle
            proc = subprocess.Popen(cmd, **popen_kwargs)
        return {
            "status": "scheduled",
            "action": action,
            "repo_root": str(root),
            "pid": proc.pid,
            "log_file": str(log_path),
        }

    lock_path = _lock_file(root)
    if not _acquire_lock(lock_path):
        return {"status": "already_running", "action": action, "repo_root": str(root)}

    try:
        git_before = git_repo_info(root)
        started_at = time.time()
        cmd = [*info["runner_prefix"], action, "--repo", str(root)]
        timeout_sec = 300 if action == "build" else 120
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        state["last_attempt_epoch"] = time.time()
        state["last_attempt_at"] = now_iso
        state["last_action"] = action

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()[:500] or f"exit code {proc.returncode}"
            if action == "update" and (
                "different repository root" in err.lower() or "rebuild it" in err.lower()
            ):
                action = "build"
                rebuild_proc = subprocess.run(
                    [*info["runner_prefix"], "build", "--repo", str(root)],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                if rebuild_proc.returncode == 0:
                    proc = rebuild_proc
                    err = ""
                else:
                    err = (rebuild_proc.stderr or rebuild_proc.stdout).strip()[:500] or err
        if proc.returncode != 0:
            state["last_error"] = err
            _write_json_atomic(state_path, state)
            record_event(
                "graph_sync",
                action=action,
                success=False,
                error=err,
                duration_ms=int((time.time() - started_at) * 1000),
                emit_errors=False,
            )
            return {
                "status": "failed",
                "action": action,
                "repo_root": str(root),
                "detail": err,
            }

        state["last_synced_sha"] = git_before.get("head")
        state["last_dirty_digest"] = git_before.get("dirty_digest") or ""
        state["last_synced_at"] = now_iso
        state["last_error"] = None
        _write_json_atomic(state_path, state)
        record_event(
            "graph_sync",
            action=action,
            success=True,
            duration_ms=int((time.time() - started_at) * 1000),
            emit_errors=False,
        )
        return {
            "status": "synced",
            "action": action,
            "repo_root": str(root),
            "head": git_before.get("head"),
        }
    finally:
        _release_lock(lock_path)


def _fast_git_head(path: Path) -> tuple[Path | None, str | None]:
    """Locate git root and HEAD SHA via pure-Python file reads (zero subprocesses)."""
    cur = path.expanduser()
    if cur.is_file():
        cur = cur.parent
    if not cur.exists():
        return None, None
    cur = cur.resolve()
    root: Path | None = None
    for candidate in (cur, *cur.parents):
        if (candidate / ".git").exists():
            root = candidate
            break
    if root is None:
        return None, None

    git_entry = root / ".git"
    if git_entry.is_file():
        text = git_entry.read_text(encoding="utf-8", errors="ignore").strip()
        if text.startswith("gitdir:"):
            git_dir = Path(text.split(":", 1)[1].strip())
            if not git_dir.is_absolute():
                git_dir = (root / git_dir).resolve()
        else:
            return root, None
    else:
        git_dir = git_entry

    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return root, None
    head_text = head_file.read_text(encoding="utf-8", errors="ignore").strip()
    if head_text.startswith("ref:"):
        ref_rel = head_text.split(":", 1)[1].strip()
        ref_path = git_dir / ref_rel
        if ref_path.is_file():
            return root, ref_path.read_text(encoding="utf-8", errors="ignore").strip() or None
        packed = git_dir / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line or line.startswith(("#", "^")):
                    continue
                parts = line.split(" ", 1)
                if len(parts) == 2 and parts[1].strip() == ref_rel:
                    return root, parts[0].strip()
        return root, None
    return root, head_text or None


def maybe_sync_in_background(path_hint: str | Path | None = None) -> dict[str, Any] | None:
    """Fast (<15ms) trigger used by hooks and MCP startup; never raises."""
    if not auto_graph_sync_enabled():
        return None
    try:
        candidate = Path(path_hint).expanduser() if path_hint else Path.cwd()
        root, head = _fast_git_head(candidate)
        if root is None:
            return None
        db_exists = (root / ".code-review-graph" / "graph.db").is_file()
        state = _read_json_safe(_state_file(root))
        last_sha = state.get("last_synced_sha")
        if db_exists and head and last_sha == head:
            return None
        return sync_graph(
            root,
            wait=False,
            respect_cooldown=True,
            fast_git_check=True,
        )
    except Exception:
        return None


def install_git_hooks(repo_root: str | Path) -> dict[str, Any]:
    """Append idempotent non-blocking graph sync snippets to post-commit & post-merge."""
    git_info = git_repo_info(repo_root)
    if not git_info.get("is_git"):
        raise ValueError(f"Not a git repository: {repo_root}")
    root = Path(git_info["repo_root"])
    hooks_dir = root / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)

    py_exe = sys.executable
    quoted_py = f'"{py_exe}"' if " " in py_exe else py_exe
    block = (
        f"{_GIT_HOOK_BEGIN}\n"
        f"if command -v auto-router >/dev/null 2>&1; then\n"
        f'  auto-router graph sync --repo "{root}" >/dev/null 2>&1 || true\n'
        f"else\n"
        f'  {quoted_py} -m router.graph_sync sync --repo "{root}" >/dev/null 2>&1 || true\n'
        f"fi\n"
        f"{_GIT_HOOK_END}\n"
    )

    updated: list[str] = []
    for hook_name in ("post-commit", "post-merge"):
        hook_path = hooks_dir / hook_name
        existing = hook_path.read_text(encoding="utf-8") if hook_path.is_file() else "#!/usr/bin/env sh\n"
        if _GIT_HOOK_BEGIN in existing:
            start = existing.index(_GIT_HOOK_BEGIN)
            end = existing.find(_GIT_HOOK_END, start)
            if end != -1:
                end += len(_GIT_HOOK_END)
                if end < len(existing) and existing[end] == "\n":
                    end += 1
                new_text = existing[:start] + block + existing[end:]
            else:
                new_text = existing
        else:
            sep = "" if existing.endswith("\n") else "\n"
            new_text = existing + sep + "\n" + block
        hook_path.write_text(new_text, encoding="utf-8")
        if os.name != "nt":
            hook_path.chmod(0o755)
        updated.append(str(hook_path))

    return {"repo_root": str(root), "hooks": updated}


def run_graph_command(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="auto-router graph")
    subparsers = parser.add_subparsers(dest="subcommand")

    sync_parser = subparsers.add_parser("sync")
    sync_parser.add_argument("--repo", default=".")
    sync_parser.add_argument("--build", action="store_true")
    sync_parser.add_argument("--wait", action="store_true")
    sync_parser.add_argument("--quiet", action="store_true")
    sync_parser.add_argument("--json", action="store_true", dest="as_json")

    status_parser = subparsers.add_parser("status")
    status_parser.add_argument("--repo", default=".")
    status_parser.add_argument("--json", action="store_true", dest="as_json")

    hooks_parser = subparsers.add_parser("install-hooks")
    hooks_parser.add_argument("--repo", default=".")
    hooks_parser.add_argument("--json", action="store_true", dest="as_json")

    ns = parser.parse_args(list(argv) if argv is not None else None)
    if ns.subcommand is None:
        parser.print_help()
        return 1

    if ns.subcommand == "status":
        payload = inspect_graph_state(ns.repo, run_status_cmd=True)
        if ns.as_json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(f"Repo:   {payload['repo_root']}")
            print(f"Status: {payload['graph_status']} — {payload['reason']}")
            print(f"Runner: {payload['runner_kind'] or 'none'} ({payload['db_path']})")
        return 0

    if ns.subcommand == "install-hooks":
        try:
            payload = install_git_hooks(ns.repo)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if ns.as_json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"Installed chained git hooks in {payload['repo_root']}:")
            for item in payload["hooks"]:
                print(f"- {item}")
        return 0

    if ns.subcommand == "sync":
        payload = sync_graph(
            ns.repo,
            wait=bool(ns.wait),
            force_build=bool(ns.build),
        )
        if not ns.quiet:
            if ns.as_json:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                print(f"Graph sync [{payload['status']}]: {payload.get('action', '')} ({payload['repo_root']})")
                if payload.get("detail"):
                    print(f"Detail: {payload['detail']}", file=sys.stderr)
        return 1 if payload["status"] in {"failed", "unavailable"} else 0

    return 1


if __name__ == "__main__":
    raise SystemExit(run_graph_command())
