"""Immutable off-checkout staging store and challenge-bound approvals for bulk-writer."""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import secrets
import tempfile
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from .compat import env_value
from .validation import OutputValidationError, validate_candidate_targets
from .writer_publish import (
    PublicationError,
    base_fingerprint,
    compute_bytes_sha256,
    inspect_base_state,
    publish_artifacts,
)

WRITER_STORE_SCHEMA_VERSION = 1
DEFAULT_CHALLENGE_TTL_SECONDS = 900
DEFAULT_APPROVAL_TTL_SECONDS = 300
MAX_PREVIEW_LINES = 800

TERMINAL_OR_NON_APPROVED = {
    "rejected",
    "applied",
    "failed",
    "stale",
    "expired",
    "cancelled",
    "recovery_required",
}


class WriterStoreError(ValueError):
    """Typed error raised by the staged writer store."""

    def __init__(self, message: str, *, code: str = "writer_store_error") -> None:
        super().__init__(message)
        self.code = code


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat()


def _parse_iso(raw: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def staging_root(base_dir: Path | str | None = None) -> Path:
    if base_dir is not None:
        return Path(base_dir).expanduser().resolve()
    configured = env_value("AUTO_ROUTER_STAGING_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / ".cache" / "auto-router" / "staging").resolve()


def _atomic_write_json(destination: Path, payload: Mapping[str, Any]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(destination.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, destination)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _digest_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _composite_artifact_digest(entries: Sequence[Mapping[str, Any]]) -> str:
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: str(item["target"])):
        digest.update(f"{entry['target']}\0{entry['sha256']}\n".encode("utf-8"))
    return digest.hexdigest()


def _normalize_target_entries(
    *,
    repo_root: Path,
    expected_targets: Sequence[str],
    artifacts: Sequence[Mapping[str, Any]],
    max_files: int,
) -> list[dict[str, Any]]:
    if not artifacts:
        raise WriterStoreError("At least one artifact is required.", code="validation_failed")
    try:
        normalized_expected = validate_candidate_targets(
            tuple(expected_targets),
            repository_root=repo_root,
            max_files=max(max_files, len(expected_targets)),
        )
        normalized_actual = validate_candidate_targets(
            tuple(str(item["target"]) for item in artifacts),
            repository_root=repo_root,
            max_files=max(max_files, len(artifacts)),
        )
    except OutputValidationError as exc:
        raise WriterStoreError(str(exc), code="validation_failed") from exc

    if set(normalized_expected) != set(normalized_actual):
        raise WriterStoreError(
            "Staged artifacts must match all prepared targets exactly.",
            code="validation_failed",
        )

    entries: list[dict[str, Any]] = []
    for item, target in zip(artifacts, normalized_actual):
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            raise WriterStoreError(
                f"Staged artifact content for {target} must be non-empty text.",
                code="validation_failed",
            )
        raw_bytes = content.encode("utf-8")
        language = item.get("language")
        if language is not None and not isinstance(language, str):
            raise WriterStoreError("Artifact language must be text.", code="validation_failed")
        entries.append(
            {
                "target": target,
                "content": content,
                "language": language,
                "sha256": compute_bytes_sha256(raw_bytes),
                "bytes": len(raw_bytes),
                "lines": len(content.splitlines()),
            }
        )
    entries.sort(key=lambda entry: entry["target"])
    return entries


def build_unified_diff(
    repo_root: Path,
    artifacts: Sequence[Mapping[str, Any]],
    *,
    target_filter: str | None = None,
) -> str:
    """Render unified diff comparing current disk targets to staged artifacts."""
    chunks: list[str] = []
    for item in artifacts:
        target = str(item["target"])
        if target_filter and target != target_filter.replace("\\", "/"):
            continue
        dest = repo_root.joinpath(*target.split("/"))
        before_lines: list[str] = []
        from_label = "/dev/null"
        if dest.is_file() and not dest.is_symlink():
            before_lines = dest.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            from_label = f"a/{target}"
        after_lines = str(item["content"]).splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=from_label,
                tofile=f"b/{target}",
            )
        )
        chunks.append("".join(diff_lines))
    return "\n".join(part for part in chunks if part).strip()


class WriterStagingStore:
    """Persistent immutable staging store outside the target checkout."""

    def __init__(
        self,
        root: Path | str | None = None,
        *,
        challenge_ttl_seconds: int = DEFAULT_CHALLENGE_TTL_SECONDS,
        approval_ttl_seconds: int = DEFAULT_APPROVAL_TTL_SECONDS,
    ) -> None:
        self.root = staging_root(root)
        self.challenge_ttl_seconds = challenge_ttl_seconds
        self.approval_ttl_seconds = approval_ttl_seconds

    @property
    def _operations_dir(self) -> Path:
        return self.root / "operations"

    @property
    def _artifacts_dir(self) -> Path:
        return self.root / "artifacts"

    @property
    def _receipts_dir(self) -> Path:
        return self.root / "receipts"

    def _operation_path(self, operation_id: str) -> Path:
        return self._operations_dir / f"{operation_id}.json"

    def _artifact_path(self, artifact_id: str) -> Path:
        return self._artifacts_dir / f"{artifact_id}.json"

    def _receipt_path(self, receipt_id: str) -> Path:
        return self._receipts_dir / f"{receipt_id}.json"

    def _load_operation(self, operation_id: str) -> dict[str, Any]:
        path = self._operation_path(operation_id)
        if not path.is_file():
            raise WriterStoreError(f"Operation not found: {operation_id}", code="operation_not_found")
        return json.loads(path.read_text(encoding="utf-8"))

    def _save_operation(self, op: dict[str, Any]) -> None:
        op["updated_at"] = _iso(_utc_now())
        _atomic_write_json(self._operation_path(op["operation_id"]), op)

    def _load_artifact(self, artifact_id: str) -> dict[str, Any]:
        path = self._artifact_path(artifact_id)
        if not path.is_file():
            raise WriterStoreError(f"Artifact not found: {artifact_id}", code="artifact_not_found")
        return json.loads(path.read_text(encoding="utf-8"))

    def _resolve_artifact_and_operation(
        self, artifact_id: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        artifact = self._load_artifact(artifact_id)
        operation = self._load_operation(artifact["operation_id"])
        return artifact, operation

    def _assert_active_artifact(
        self, artifact: Mapping[str, Any], operation: Mapping[str, Any]
    ) -> None:
        if operation.get("active_artifact_id") != artifact["artifact_id"]:
            raise WriterStoreError(
                "Artifact revision is superseded by a newer revision; preview the latest artifact.",
                code="invalid_state",
            )

    def _verify_base_preconditions(self, op: dict[str, Any]) -> str:
        root = Path(op["repo_root"])
        targets = tuple(op["targets"])
        try:
            current_state = inspect_base_state(root, targets, max_files=len(targets))
        except PublicationError as exc:
            op["state"] = "stale"
            op["last_error"] = {"code": exc.code, "message": str(exc)}
            self._save_operation(op)
            raise WriterStoreError(str(exc), code=exc.code) from exc

        for target in targets:
            exists_now = current_state[target]["exists"]
            if not op["allow_existing"] and exists_now:
                op["state"] = "stale"
                op["last_error"] = {
                    "code": "target_exists",
                    "message": f"Target already exists on disk: {target}",
                }
                self._save_operation(op)
                raise WriterStoreError(
                    f"Target already exists on disk (no-clobber): {target}",
                    code="precondition_failed",
                )
        fp = base_fingerprint(current_state)
        if fp != op["base_fingerprint"]:
            op["state"] = "stale"
            op["last_error"] = {
                "code": "base_mismatch",
                "message": "Target base state on disk changed since preparation.",
            }
            self._save_operation(op)
            raise WriterStoreError(
                "Target base state on disk changed since preparation.",
                code="precondition_failed",
            )
        return fp

    def prepare(
        self,
        *,
        repo_root: str | Path,
        targets: Sequence[str],
        question: str = "",
        references: Sequence[str] = (),
        allow_existing: bool = False,
        max_files: int = 10,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        root = Path(repo_root).resolve()
        if not root.is_dir():
            raise WriterStoreError(f"Repository root does not exist: {repo_root}", code="validation_failed")
        if not targets:
            raise WriterStoreError("At least one target is required.", code="validation_failed")
        try:
            normalized_targets = validate_candidate_targets(
                tuple(targets),
                repository_root=root,
                max_files=max(max_files, len(targets)),
            )
        except OutputValidationError as exc:
            raise WriterStoreError(str(exc), code="validation_failed") from exc

        try:
            base_state = inspect_base_state(root, normalized_targets, max_files=len(normalized_targets))
        except PublicationError as exc:
            raise WriterStoreError(str(exc), code=exc.code) from exc

        if not allow_existing:
            existing = [t for t, entry in base_state.items() if entry["exists"]]
            if existing:
                raise WriterStoreError(
                    f"Target already exists (pass --allow-existing to update): {', '.join(existing)}",
                    code="precondition_failed",
                )

        input_spec = {
            "repo_root": str(root),
            "targets": list(normalized_targets),
            "question": question,
            "references": sorted(str(ref) for ref in references),
            "allow_existing": bool(allow_existing),
        }
        frozen_digest = _digest_json(input_spec)

        if idempotency_key:
            for existing_path in sorted(self._operations_dir.glob("op_*.json")):
                existing = json.loads(existing_path.read_text(encoding="utf-8"))
                recorded = existing.get("idempotency", {}).get(f"prepare:{idempotency_key}")
                if recorded is not None:
                    if existing.get("frozen_input_digest") != frozen_digest:
                        raise WriterStoreError(
                            "Idempotency key reused with different prepare inputs.",
                            code="idempotency_conflict",
                        )
                    return recorded

        op_id = f"op_{uuid.uuid4().hex[:12]}"
        now = _iso(_utc_now())
        fp = base_fingerprint(base_state)
        summary = {
            "operation_id": op_id,
            "state": "prepared",
            "repo_root": str(root),
            "targets": list(normalized_targets),
            "allow_existing": bool(allow_existing),
            "frozen_input_digest": frozen_digest,
            "base_fingerprint": fp,
        }
        operation = {
            "schema_version": WRITER_STORE_SCHEMA_VERSION,
            "operation_id": op_id,
            "repo_root": str(root),
            "targets": list(normalized_targets),
            "question": question,
            "references": list(references),
            "allow_existing": bool(allow_existing),
            "frozen_input_digest": frozen_digest,
            "base_state": base_state,
            "base_fingerprint": fp,
            "state": "prepared",
            "active_revision": 0,
            "active_artifact_id": None,
            "revisions": [],
            "idempotency": {f"prepare:{idempotency_key}": summary} if idempotency_key else {},
            "challenge": None,
            "approval": None,
            "receipt": None,
            "last_error": None,
            "created_at": now,
            "updated_at": now,
        }
        self._save_operation(operation)
        return summary

    def stage_artifacts(
        self,
        *,
        operation_id: str,
        artifacts: Sequence[Mapping[str, Any]],
        source: str = "worker",
        request_id: str | None = None,
        model: str | None = None,
        max_files: int = 10,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        op = self._load_operation(operation_id)
        if op["state"] in {"applied", "cancelled", "recovery_required"}:
            raise WriterStoreError(
                f"Cannot stage new artifacts while operation is {op['state']}.",
                code="invalid_state",
            )

        root = Path(op["repo_root"])
        entries = _normalize_target_entries(
            repo_root=root,
            expected_targets=op["targets"],
            artifacts=artifacts,
            max_files=max_files,
        )
        content_sha256 = _composite_artifact_digest(entries)

        if idempotency_key:
            recorded = op.get("idempotency", {}).get(f"stage:{idempotency_key}")
            if recorded is not None:
                if recorded.get("content_sha256") != content_sha256:
                    raise WriterStoreError(
                        "Idempotency key reused with different artifact content.",
                        code="idempotency_conflict",
                    )
                return recorded

        revision = int(op.get("active_revision", 0)) + 1
        artifact_id = f"art_{operation_id[3:]}_{revision}_{content_sha256[:8]}"
        now = _iso(_utc_now())
        total_bytes = sum(entry["bytes"] for entry in entries)
        total_lines = sum(entry["lines"] for entry in entries)

        artifact_doc = {
            "schema_version": WRITER_STORE_SCHEMA_VERSION,
            "artifact_id": artifact_id,
            "operation_id": operation_id,
            "revision": revision,
            "repo_root": op["repo_root"],
            "source": source,
            "request_id": request_id,
            "model": model,
            "content_sha256": content_sha256,
            "total_bytes": total_bytes,
            "total_lines": total_lines,
            "artifacts": entries,
            "created_at": now,
        }
        _atomic_write_json(self._artifact_path(artifact_id), artifact_doc)

        summary = {
            "operation_id": operation_id,
            "artifact_id": artifact_id,
            "revision": revision,
            "state": "staged",
            "source": source,
            "request_id": request_id,
            "model": model,
            "content_sha256": content_sha256,
            "base_fingerprint": op["base_fingerprint"],
            "total_bytes": total_bytes,
            "total_lines": total_lines,
            "targets": [
                {
                    "target": entry["target"],
                    "sha256": entry["sha256"],
                    "bytes": entry["bytes"],
                    "lines": entry["lines"],
                    "language": entry["language"],
                }
                for entry in entries
            ],
        }

        op["state"] = "staged"
        op["active_revision"] = revision
        op["active_artifact_id"] = artifact_id
        op.setdefault("revisions", []).append(artifact_id)
        # Invalidate any prior review challenge or approval whenever a new revision is staged.
        op["challenge"] = None
        op["approval"] = None
        op["last_error"] = None
        if idempotency_key:
            op.setdefault("idempotency", {})[f"stage:{idempotency_key}"] = summary
        self._save_operation(op)
        return summary

    def stage_direct(
        self,
        *,
        repo_root: str | Path,
        artifacts: Sequence[Mapping[str, Any]],
        question: str = "",
        references: Sequence[str] = (),
        allow_existing: bool = False,
        source: str = "parent_stage",
        request_id: str | None = None,
        model: str | None = None,
        max_files: int = 10,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        targets = [str(item["target"]) for item in artifacts]
        prepared = self.prepare(
            repo_root=repo_root,
            targets=targets,
            question=question,
            references=references,
            allow_existing=allow_existing,
            max_files=max_files,
            idempotency_key=f"direct:{idempotency_key}" if idempotency_key else None,
        )
        return self.stage_artifacts(
            operation_id=prepared["operation_id"],
            artifacts=artifacts,
            source=source,
            request_id=request_id,
            model=model,
            max_files=max_files,
            idempotency_key=idempotency_key,
        )

    def preview(
        self,
        *,
        artifact_id: str,
        session_id: str,
        expected_digest: str | None = None,
        mode: str = "diff",
        target: str | None = None,
        offset: int = 0,
        limit: int = MAX_PREVIEW_LINES,
    ) -> dict[str, Any]:
        if mode not in {"diff", "content"}:
            raise WriterStoreError("Preview mode must be 'diff' or 'content'.", code="validation_failed")
        if offset < 0 or limit <= 0 or limit > MAX_PREVIEW_LINES:
            raise WriterStoreError(
                f"Preview range invalid (offset >= 0, 1 <= limit <= {MAX_PREVIEW_LINES}).",
                code="validation_failed",
            )

        artifact, op = self._resolve_artifact_and_operation(artifact_id)
        self._assert_active_artifact(artifact, op)

        if op["state"] in TERMINAL_OR_NON_APPROVED:
            raise WriterStoreError(
                f"Cannot preview artifact in state '{op['state']}'.",
                code="invalid_state",
            )
        if expected_digest and expected_digest != artifact["content_sha256"]:
            raise WriterStoreError(
                "Expected digest does not match staged artifact digest.",
                code="precondition_failed",
            )

        current_fp = self._verify_base_preconditions(op)
        repo_root = Path(op["repo_root"])

        if mode == "diff":
            full_text = build_unified_diff(repo_root, artifact["artifacts"], target_filter=target)
            all_lines = full_text.splitlines()
            sliced = "\n".join(all_lines[offset : offset + limit])
            body_payload: dict[str, Any] = {
                "mode": "diff",
                "diff": sliced,
                "offset": offset,
                "limit": limit,
                "total_lines": len(all_lines),
                "truncated": offset + limit < len(all_lines),
            }
        else:
            files_view: list[dict[str, Any]] = []
            max_lines = 0
            truncated = False
            normalized_filter = target.replace("\\", "/") if target else None
            for entry in artifact["artifacts"]:
                if normalized_filter and entry["target"] != normalized_filter:
                    continue
                lines = str(entry["content"]).splitlines()
                max_lines = max(max_lines, len(lines))
                if offset + limit < len(lines):
                    truncated = True
                files_view.append(
                    {
                        "target": entry["target"],
                        "sha256": entry["sha256"],
                        "total_lines": len(lines),
                        "content": "\n".join(lines[offset : offset + limit]),
                    }
                )
            if normalized_filter and not files_view:
                raise WriterStoreError(f"Target not found in artifact: {target}", code="validation_failed")
            body_payload = {
                "mode": "content",
                "files": files_view,
                "offset": offset,
                "limit": limit,
                "total_lines": max_lines,
                "truncated": truncated,
            }

        expires_at = _iso(_utc_now() + dt.timedelta(seconds=self.challenge_ttl_seconds))
        challenge_token = f"chk_{secrets.token_urlsafe(24)}"
        challenge = {
            "challenge_token": challenge_token,
            "session_id": session_id,
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "content_sha256": artifact["content_sha256"],
            "base_fingerprint": current_fp,
            "expires_at": expires_at,
        }
        op["challenge"] = challenge
        self._save_operation(op)

        return {
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "state": op["state"],
            "content_sha256": artifact["content_sha256"],
            "base_fingerprint": current_fp,
            "review_challenge": {
                "challenge_token": challenge_token,
                "expires_at": expires_at,
                "content_sha256": artifact["content_sha256"],
            },
            **body_payload,
        }

    def approve(
        self,
        *,
        artifact_id: str,
        session_id: str,
        challenge_token: str,
        expected_digest: str,
    ) -> dict[str, Any]:
        artifact, op = self._resolve_artifact_and_operation(artifact_id)
        self._assert_active_artifact(artifact, op)

        if op["state"] not in {"staged", "approved"}:
            raise WriterStoreError(
                f"Cannot approve artifact in state '{op['state']}'.",
                code="invalid_state",
            )

        challenge = op.get("challenge")
        if not isinstance(challenge, dict):
            raise WriterStoreError(
                "No active review challenge; preview the artifact first.",
                code="challenge_invalid",
            )
        if not secrets.compare_digest(str(challenge.get("challenge_token", "")), challenge_token):
            raise WriterStoreError("Review challenge token does not match.", code="challenge_invalid")
        if challenge.get("session_id") != session_id:
            raise WriterStoreError(
                "Review challenge belongs to a different session.",
                code="challenge_invalid",
            )
        if challenge.get("artifact_id") != artifact_id:
            raise WriterStoreError(
                "Review challenge does not match this artifact.",
                code="challenge_invalid",
            )
        if _parse_iso(str(challenge["expires_at"])) <= _utc_now():
            op["challenge"] = None
            op["state"] = "expired"
            self._save_operation(op)
            raise WriterStoreError(
                "Review challenge expired; preview again to obtain a fresh challenge.",
                code="challenge_invalid",
            )
        if expected_digest != artifact["content_sha256"]:
            raise WriterStoreError(
                "Expected digest does not match staged artifact.",
                code="precondition_failed",
            )

        current_fp = self._verify_base_preconditions(op)
        if current_fp != challenge.get("base_fingerprint"):
            raise WriterStoreError(
                "Repository base state changed after preview; preview again.",
                code="precondition_failed",
            )

        expires_at = _iso(_utc_now() + dt.timedelta(seconds=self.approval_ttl_seconds))
        approval = {
            "approval_id": f"apr_{uuid.uuid4().hex[:12]}",
            "approval_token": f"tok_{secrets.token_urlsafe(24)}",
            "session_id": session_id,
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "content_sha256": artifact["content_sha256"],
            "base_fingerprint": current_fp,
            "expires_at": expires_at,
        }
        op["challenge"] = None
        op["approval"] = approval
        op["state"] = "approved"
        op["last_error"] = None
        self._save_operation(op)
        return {
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "state": "approved",
            "approval_id": approval["approval_id"],
            "approval_token": approval["approval_token"],
            "content_sha256": artifact["content_sha256"],
            "base_fingerprint": current_fp,
            "expires_at": expires_at,
        }

    def reject(self, *, artifact_id: str, reason: str = "") -> dict[str, Any]:
        artifact, op = self._resolve_artifact_and_operation(artifact_id)
        if op["state"] in {"applied", "applying"}:
            raise WriterStoreError(
                f"Cannot reject artifact in state '{op['state']}'.",
                code="invalid_state",
            )
        op["state"] = "rejected"
        op["challenge"] = None
        op["approval"] = None
        if reason:
            op["last_error"] = {"code": "rejected", "message": reason}
        self._save_operation(op)
        return {
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "state": "rejected",
            "reason": reason,
        }

    def apply(
        self,
        *,
        artifact_id: str,
        session_id: str,
        approval_token: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        artifact, op = self._resolve_artifact_and_operation(artifact_id)
        self._assert_active_artifact(artifact, op)

        if idempotency_key:
            recorded = op.get("idempotency", {}).get(f"apply:{idempotency_key}")
            if recorded is not None:
                if recorded.get("artifact_id") != artifact_id:
                    raise WriterStoreError(
                        "Apply idempotency key reused for a different artifact.",
                        code="idempotency_conflict",
                    )
                return recorded

        if op["state"] != "approved":
            raise WriterStoreError(
                f"Artifact must be approved before applying (current state: {op['state']}).",
                code="invalid_state",
            )

        approval = op.get("approval")
        if not isinstance(approval, dict):
            raise WriterStoreError("Missing approval receipt.", code="approval_invalid")
        if not secrets.compare_digest(str(approval.get("approval_token", "")), approval_token):
            raise WriterStoreError("Approval token does not match.", code="approval_invalid")
        if approval.get("session_id") != session_id:
            raise WriterStoreError(
                "Approval receipt belongs to a different session.",
                code="approval_invalid",
            )
        if approval.get("artifact_id") != artifact_id or approval.get("content_sha256") != artifact["content_sha256"]:
            raise WriterStoreError(
                "Approval receipt does not match this artifact revision.",
                code="approval_invalid",
            )
        if _parse_iso(str(approval["expires_at"])) <= _utc_now():
            op["approval"] = None
            op["state"] = "expired"
            self._save_operation(op)
            raise WriterStoreError("Approval receipt expired.", code="approval_invalid")

        self._verify_base_preconditions(op)
        op["state"] = "applying"
        self._save_operation(op)

        try:
            published = publish_artifacts(
                repo_root=op["repo_root"],
                artifacts=artifact["artifacts"],
                expected_base_state=op["base_state"],
                allow_existing=bool(op["allow_existing"]),
            )
        except PublicationError as exc:
            op["state"] = "recovery_required" if exc.code == "rollback_failed" else "failed"
            op["approval"] = None
            op["last_error"] = {"code": exc.code, "message": str(exc)}
            self._save_operation(op)
            raise WriterStoreError(str(exc), code=exc.code) from exc

        receipt_id = f"rcpt_{uuid.uuid4().hex[:12]}"
        applied_at = _iso(_utc_now())
        receipt = {
            "schema_version": WRITER_STORE_SCHEMA_VERSION,
            "receipt_id": receipt_id,
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "approval_id": approval["approval_id"],
            "repo_root": op["repo_root"],
            "content_sha256": artifact["content_sha256"],
            "applied_at": applied_at,
            "published": published,
        }
        _atomic_write_json(self._receipt_path(receipt_id), receipt)

        result = {
            "operation_id": op["operation_id"],
            "artifact_id": artifact_id,
            "revision": artifact["revision"],
            "state": "applied",
            "receipt_id": receipt_id,
            "applied_at": applied_at,
            "content_sha256": artifact["content_sha256"],
            "published": published,
        }
        op["state"] = "applied"
        op["approval"] = None
        op["receipt"] = receipt
        op["last_error"] = None
        if idempotency_key:
            op.setdefault("idempotency", {})[f"apply:{idempotency_key}"] = result
        self._save_operation(op)
        return result

    def status(self, identifier: str) -> dict[str, Any]:
        if identifier.startswith("art_"):
            artifact, op = self._resolve_artifact_and_operation(identifier)
        else:
            op = self._load_operation(identifier)
            artifact = (
                self._load_artifact(op["active_artifact_id"])
                if op.get("active_artifact_id")
                else None
            )

        return {
            "operation_id": op["operation_id"],
            "state": op["state"],
            "repo_root": op["repo_root"],
            "targets": op["targets"],
            "allow_existing": op["allow_existing"],
            "active_revision": op["active_revision"],
            "active_artifact_id": op.get("active_artifact_id"),
            "content_sha256": artifact["content_sha256"] if artifact else None,
            "base_fingerprint": op["base_fingerprint"],
            "revisions": op.get("revisions", []),
            "has_challenge": op.get("challenge") is not None,
            "has_approval": op.get("approval") is not None,
            "receipt": op.get("receipt"),
            "last_error": op.get("last_error"),
            "created_at": op["created_at"],
            "updated_at": op["updated_at"],
        }

    def list_operations(self, *, limit: int = 20) -> list[dict[str, Any]]:
        if not self._operations_dir.is_dir():
            return []
        ops: list[dict[str, Any]] = []
        for path in self._operations_dir.glob("op_*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                ops.append(
                    {
                        "operation_id": data["operation_id"],
                        "state": data["state"],
                        "repo_root": data["repo_root"],
                        "targets": data["targets"],
                        "active_artifact_id": data.get("active_artifact_id"),
                        "updated_at": data["updated_at"],
                    }
                )
            except (OSError, KeyError, json.JSONDecodeError):
                continue
        ops.sort(key=lambda item: item["updated_at"], reverse=True)
        return ops[:limit]
