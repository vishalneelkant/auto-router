"""Shared staged-writer orchestration, telemetry, and CLI command handlers."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from .compat import env_value
from .contracts import FallbackResult, Operation, Risk, RouteRequest, RoutingContext, WorkerResult
from .telemetry import record_event
from .writer_store import MAX_PREVIEW_LINES, WriterStagingStore, WriterStoreError


def assert_not_nested_worker() -> None:
    """Block worker subprocesses from exercising approval, apply, or nested writer servers."""
    if env_value("AUTO_ROUTER_NESTED") == "1" or env_value("AUTO_ROUTER_DISABLE_NESTED") == "1":
        raise WriterStoreError(
            "Worker subprocesses cannot approve, apply, or launch nested writer actions.",
            code="approval_invalid",
        )


def _extract_artifacts_from_worker_result(
    result: WorkerResult,
    *,
    targets: Sequence[str],
) -> list[dict[str, Any]]:
    output = result.payload.get("worker_output")
    if not isinstance(output, Mapping):
        raise WriterStoreError("Worker result is missing 'worker_output'.", code="validation_failed")
    if result.output_schema == "candidate_batch":
        artifacts = output.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            raise WriterStoreError("Candidate batch contains no artifacts.", code="validation_failed")
        return [dict(item) for item in artifacts]
    target = output.get("target") or (targets[0] if len(targets) == 1 else None)
    if not target:
        raise WriterStoreError(
            "Single candidate_code result requires a target path for staging.",
            code="validation_failed",
        )
    return [
        {
            "target": str(target),
            "content": output.get("content", ""),
            "language": output.get("language"),
        }
    ]


class WriterService:
    """High-level staged-writer coordinator shared by CLI commands and MCP tools."""

    def __init__(
        self,
        *,
        store: WriterStagingStore | None = None,
        telemetry_destination: Path | str | None = None,
    ) -> None:
        self.store = store or WriterStagingStore()
        self.telemetry_destination = telemetry_destination

    def _record_phase(
        self,
        event_type: str,
        *,
        operation_id: str,
        request_id: str | None = None,
        **fields: Any,
    ) -> None:
        correlation_id = request_id or operation_id
        clean = {key: value for key, value in fields.items() if value is not None}
        record_event(
            event_type,
            destination=self.telemetry_destination,
            request_id=correlation_id,
            operation_id=operation_id,
            profile="bulk-writer",
            route="bulk-writer",
            operation="generate",
            emit_errors=False,
            **clean,
        )

    def capabilities(self, *, repo_root: str | Path | None = None) -> dict[str, Any]:
        from workers import claude_backend, resolver

        probes = (
            ("copilot_cli", resolver.resolve_copilot_launcher),
            ("claude_code_cli", claude_backend.resolve_claude_launcher),
        )
        backends: dict[str, Any] = {}
        for backend, launcher_probe in probes:
            try:
                launcher = launcher_probe()
                backends[backend] = {
                    "available": True,
                    "detail": launcher[0] if launcher else "",
                }
            except Exception as exc:
                backends[backend] = {"available": False, "detail": str(exc)}

        return {
            "staging_root": str(self.store.root),
            "repo_root": str(Path(repo_root).resolve()) if repo_root else None,
            "operations": [
                "prepare",
                "generate",
                "stage",
                "preview",
                "approve",
                "reject",
                "apply",
                "status",
            ],
            "backends": backends,
            "nested_worker": env_value("AUTO_ROUTER_NESTED") == "1",
        }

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
        result = self.store.prepare(
            repo_root=repo_root,
            targets=targets,
            question=question,
            references=references,
            allow_existing=allow_existing,
            max_files=max_files,
            idempotency_key=idempotency_key,
        )
        self._record_phase(
            "writer_prepared",
            operation_id=result["operation_id"],
            target_count=len(result["targets"]),
            allow_existing=result["allow_existing"],
            frozen_input_digest=result["frozen_input_digest"],
        )
        return result

    def stage_worker_result(
        self,
        *,
        result: WorkerResult,
        request: RouteRequest,
        allow_existing: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if result.capability != "bulk-writer":
            raise WriterStoreError(
                f"Only bulk-writer results can be staged (got {result.capability}).",
                code="validation_failed",
            )
        targets = list(request.payload.get("targets") or ())
        artifacts = _extract_artifacts_from_worker_result(result, targets=[str(t) for t in targets])
        if not targets:
            targets = [item["target"] for item in artifacts]
        repo_root = request.context.cwd or "."
        prepared = self.prepare(
            repo_root=repo_root,
            targets=targets,
            question=str(request.payload.get("question") or request.payload.get("intent") or ""),
            references=request.references,
            allow_existing=allow_existing,
            idempotency_key=f"auto:{request.request_id}" if not idempotency_key else f"prep:{idempotency_key}",
        )
        staged = self.store.stage_artifacts(
            operation_id=prepared["operation_id"],
            artifacts=artifacts,
            source="worker",
            request_id=request.request_id,
            model=str(result.payload.get("model")) if result.payload.get("model") else None,
            max_files=max(10, len(targets)),
            idempotency_key=idempotency_key,
        )
        self._record_phase(
            "writer_staged",
            operation_id=staged["operation_id"],
            request_id=request.request_id,
            artifact_id=staged["artifact_id"],
            revision=staged["revision"],
            source="worker",
            model=staged.get("model"),
            content_sha256=staged["content_sha256"],
            total_bytes=staged["total_bytes"],
            total_lines=staged["total_lines"],
            target_count=len(staged["targets"]),
        )
        return staged

    def generate(
        self,
        *,
        operation_id: str,
        dispatcher: Any,
        worker_backend: str | None = None,
        parent_model: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        assert_not_nested_worker()
        op = self.store._load_operation(operation_id)
        if op["state"] in {"applied", "cancelled", "recovery_required"}:
            raise WriterStoreError(
                f"Cannot generate artifacts while operation is {op['state']}.",
                code="invalid_state",
            )
        if not op.get("question"):
            raise WriterStoreError(
                "Prepared operation requires a 'question' before worker generation.",
                code="precondition_failed",
            )
        if not op.get("references"):
            raise WriterStoreError(
                "Prepared operation requires at least one reference path for bulk-writer.",
                code="precondition_failed",
            )

        if idempotency_key:
            recorded = op.get("idempotency", {}).get(f"stage:{idempotency_key}")
            if recorded is not None:
                return recorded

        op["state"] = "generating"
        self.store._save_operation(op)

        request_id = f"wr-{operation_id}-{uuid.uuid4().hex[:6]}"
        expected_output = "candidate_batch" if len(op["targets"]) > 1 else "candidate_batch"
        payload: dict[str, Any] = {
            "question": op["question"],
            "expected_output": expected_output,
            "paths": list(op["references"]),
            "targets": list(op["targets"]),
        }
        if worker_backend:
            payload["worker_backend"] = worker_backend

        request = RouteRequest(
            schema_version=1,
            request_id=request_id,
            operation=Operation.GENERATE,
            risk=Risk.LOW,
            context=RoutingContext(
                repository=Path(op["repo_root"]).name or "repo",
                cwd=op["repo_root"],
                file_count=len(op["references"]),
            ),
            references=tuple(op["references"]),
            payload=payload,
        )
        result = dispatcher.execute(request)
        if isinstance(result, FallbackResult):
            op["state"] = "failed"
            op["last_error"] = {"code": "worker_fallback", "message": result.summary}
            self.store._save_operation(op)
            self._record_phase(
                "writer_failed",
                operation_id=operation_id,
                request_id=request_id,
                error_code="worker_fallback",
                fallback_used=True,
                success=False,
            )
            return {
                "operation_id": operation_id,
                "state": "failed",
                "fallback": result.to_dict(),
            }

        artifacts = _extract_artifacts_from_worker_result(result, targets=op["targets"])
        staged = self.store.stage_artifacts(
            operation_id=operation_id,
            artifacts=artifacts,
            source="worker",
            request_id=request_id,
            model=str(result.payload.get("model")) if result.payload.get("model") else None,
            max_files=max(10, len(op["targets"])),
            idempotency_key=idempotency_key,
        )
        self._record_phase(
            "writer_staged",
            operation_id=operation_id,
            request_id=request_id,
            artifact_id=staged["artifact_id"],
            revision=staged["revision"],
            source="worker",
            model=staged.get("model"),
            content_sha256=staged["content_sha256"],
            total_bytes=staged["total_bytes"],
            total_lines=staged["total_lines"],
            target_count=len(staged["targets"]),
        )
        return staged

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
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        staged = self.store.stage_direct(
            repo_root=repo_root,
            artifacts=artifacts,
            question=question,
            references=references,
            allow_existing=allow_existing,
            source=source,
            request_id=request_id,
            max_files=max(10, len(artifacts)),
            idempotency_key=idempotency_key,
        )
        self._record_phase(
            "writer_staged",
            operation_id=staged["operation_id"],
            request_id=request_id,
            artifact_id=staged["artifact_id"],
            revision=staged["revision"],
            source=source,
            content_sha256=staged["content_sha256"],
            total_bytes=staged["total_bytes"],
            total_lines=staged["total_lines"],
            target_count=len(staged["targets"]),
        )
        return staged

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
        previewed = self.store.preview(
            artifact_id=artifact_id,
            session_id=session_id,
            expected_digest=expected_digest,
            mode=mode,
            target=target,
            offset=offset,
            limit=limit,
        )
        self._record_phase(
            "writer_previewed",
            operation_id=previewed["operation_id"],
            artifact_id=artifact_id,
            revision=previewed["revision"],
            content_sha256=previewed["content_sha256"],
            preview_mode=mode,
        )
        return previewed

    def approve(
        self,
        *,
        artifact_id: str,
        session_id: str,
        challenge_token: str,
        expected_digest: str,
    ) -> dict[str, Any]:
        assert_not_nested_worker()
        approved = self.store.approve(
            artifact_id=artifact_id,
            session_id=session_id,
            challenge_token=challenge_token,
            expected_digest=expected_digest,
        )
        self._record_phase(
            "writer_approved",
            operation_id=approved["operation_id"],
            artifact_id=artifact_id,
            revision=approved["revision"],
            approval_id=approved["approval_id"],
            content_sha256=approved["content_sha256"],
        )
        return approved

    def reject(self, *, artifact_id: str, reason: str = "") -> dict[str, Any]:
        rejected = self.store.reject(artifact_id=artifact_id, reason=reason)
        self._record_phase(
            "writer_rejected",
            operation_id=rejected["operation_id"],
            artifact_id=artifact_id,
            revision=rejected["revision"],
            reason=reason or None,
        )
        return rejected

    def apply(
        self,
        *,
        artifact_id: str,
        session_id: str,
        approval_token: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        assert_not_nested_worker()
        try:
            applied = self.store.apply(
                artifact_id=artifact_id,
                session_id=session_id,
                approval_token=approval_token,
                idempotency_key=idempotency_key,
            )
        except WriterStoreError as exc:
            artifact = self.store._load_artifact(artifact_id)
            self._record_phase(
                "writer_failed",
                operation_id=artifact["operation_id"],
                request_id=artifact.get("request_id"),
                artifact_id=artifact_id,
                error_code=exc.code,
                success=False,
            )
            raise

        artifact = self.store._load_artifact(artifact_id)
        self._record_phase(
            "writer_applied",
            operation_id=applied["operation_id"],
            request_id=artifact.get("request_id"),
            artifact_id=artifact_id,
            revision=applied["revision"],
            receipt_id=applied["receipt_id"],
            content_sha256=applied["content_sha256"],
            target_count=len(applied["published"]),
            success=True,
        )
        return applied

    def status(self, identifier: str) -> dict[str, Any]:
        return self.store.status(identifier)

    def list_operations(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.list_operations(limit=limit)


def _dump(payload: Any) -> str:
    return json.dumps(payload, indent=2, sort_keys=True)


def run_writer_command(
    command: str,
    argv: Sequence[str],
    *,
    service: WriterService | None = None,
) -> int:
    """Execute staged-writer CLI subcommands (`stage`, `preview`, `apply`, `reject`, `status`)."""
    svc = service or WriterService()
    try:
        if command == "stage":
            parser = argparse.ArgumentParser(prog="auto-router stage")
            parser.add_argument("--cwd", default=".")
            parser.add_argument("--target", "--targets", nargs="+", dest="targets", required=True)
            parser.add_argument("--content")
            parser.add_argument("--from-file")
            parser.add_argument("--language")
            parser.add_argument("--allow-existing", action="store_true")
            parser.add_argument("--request-id")
            parser.add_argument("--json", action="store_true", dest="as_json")
            ns = parser.parse_args(list(argv))

            if len(ns.targets) != 1:
                raise WriterStoreError(
                    "`auto-router stage` accepts one --target for direct file content; "
                    "for multi-target generation use `auto-router execute --stage`.",
                    code="validation_failed",
                )
            if ns.from_file:
                text = Path(ns.from_file).read_text(encoding="utf-8")
            elif ns.content is not None:
                text = ns.content
            elif not sys.stdin.isatty():
                text = sys.stdin.read()
            else:
                raise WriterStoreError(
                    "Provide --content, --from-file, or piped stdin to stage.",
                    code="validation_failed",
                )

            staged = svc.stage_direct(
                repo_root=ns.cwd,
                artifacts=[{"target": ns.targets[0], "content": text, "language": ns.language}],
                allow_existing=ns.allow_existing,
                request_id=ns.request_id,
            )
            if ns.as_json:
                print(_dump(staged))
            else:
                print(
                    f"Staged {staged['artifact_id']} (rev {staged['revision']}, "
                    f"{staged['total_lines']} lines, sha256={staged['content_sha256'][:12]}).\n"
                    f"Preview: auto-router preview {staged['artifact_id']}\n"
                    f"Apply:   auto-router apply {staged['artifact_id']} --approve"
                )
            return 0

        if command == "preview":
            parser = argparse.ArgumentParser(prog="auto-router preview")
            parser.add_argument("artifact_id")
            parser.add_argument("--content", action="store_true")
            parser.add_argument("--target")
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--limit", type=int, default=MAX_PREVIEW_LINES)
            parser.add_argument("--json", action="store_true", dest="as_json")
            ns = parser.parse_args(list(argv))

            mode = "content" if ns.content else "diff"
            res = svc.preview(
                artifact_id=ns.artifact_id,
                session_id="cli-local",
                mode=mode,
                target=ns.target,
                offset=ns.offset,
                limit=ns.limit,
            )
            if ns.as_json:
                print(_dump(res))
            else:
                print(f"Artifact: {res['artifact_id']} (rev {res['revision']}, state={res['state']})")
                print(f"Digest:   {res['content_sha256']}")
                print(f"Challenge:{res['review_challenge']['challenge_token']}")
                print("-" * 60)
                if mode == "diff":
                    print(res["diff"] or "(no diff)")
                else:
                    for item in res["files"]:
                        print(f"=== {item['target']} ({item['total_lines']} lines) ===")
                        print(item["content"])
                if res["truncated"]:
                    print("... [output truncated; pass --offset / --limit to paginate]")
            return 0

        if command == "apply":
            parser = argparse.ArgumentParser(prog="auto-router apply")
            parser.add_argument("artifact_id")
            parser.add_argument("--approve", action="store_true")
            parser.add_argument("--challenge")
            parser.add_argument("--approval-token")
            parser.add_argument("--expected-digest")
            parser.add_argument("--idempotency-key")
            parser.add_argument("--json", action="store_true", dest="as_json")
            ns = parser.parse_args(list(argv))

            assert_not_nested_worker()
            session_id = "cli-local"
            approval_token = ns.approval_token
            if not approval_token:
                if not ns.approve:
                    raise WriterStoreError(
                        "Pass --approve after inspecting `auto-router preview <artifact_id>`, "
                        "or supply --approval-token.",
                        code="approval_invalid",
                    )
                status = svc.status(ns.artifact_id)
                digest = ns.expected_digest or status["content_sha256"]
                challenge_token = ns.challenge
                if not challenge_token:
                    previewed = svc.preview(
                        artifact_id=ns.artifact_id,
                        session_id=session_id,
                        expected_digest=digest,
                    )
                    challenge_token = previewed["review_challenge"]["challenge_token"]
                approved = svc.approve(
                    artifact_id=ns.artifact_id,
                    session_id=session_id,
                    challenge_token=challenge_token,
                    expected_digest=digest,
                )
                approval_token = approved["approval_token"]

            applied = svc.apply(
                artifact_id=ns.artifact_id,
                session_id=session_id,
                approval_token=approval_token,
                idempotency_key=ns.idempotency_key,
            )
            if ns.as_json:
                print(_dump(applied))
            else:
                targets_str = ", ".join(item["target"] for item in applied["published"])
                print(
                    f"Applied {applied['artifact_id']} -> {targets_str} "
                    f"(receipt={applied['receipt_id']})"
                )
            return 0

        if command == "reject":
            parser = argparse.ArgumentParser(prog="auto-router reject")
            parser.add_argument("artifact_id")
            parser.add_argument("--reason", default="")
            parser.add_argument("--json", action="store_true", dest="as_json")
            ns = parser.parse_args(list(argv))
            rejected = svc.reject(artifact_id=ns.artifact_id, reason=ns.reason)
            print(_dump(rejected) if ns.as_json else f"Rejected {rejected['artifact_id']}")
            return 0

        if command == "status":
            parser = argparse.ArgumentParser(prog="auto-router status")
            parser.add_argument("identifier", nargs="?")
            parser.add_argument("--limit", type=int, default=20)
            parser.add_argument("--json", action="store_true", dest="as_json")
            ns = parser.parse_args(list(argv))
            payload = (
                svc.status(ns.identifier)
                if ns.identifier
                else {"operations": svc.list_operations(limit=ns.limit)}
            )
            print(_dump(payload))
            return 0

        raise WriterStoreError(f"Unknown writer command: {command}", code="validation_failed")
    except WriterStoreError as exc:
        print(f"Error [{exc.code}]: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
