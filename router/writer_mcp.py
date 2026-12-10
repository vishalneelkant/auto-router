"""Zero-dependency JSON-RPC 2.0 MCP stdio server for Auto Router staged writer."""

from __future__ import annotations

import contextlib
import json
import sys
import uuid
from pathlib import Path
from typing import Any, BinaryIO, Callable, Mapping

from .dispatcher import RouterDispatcher
from .writer_service import WriterService, assert_not_nested_worker
from .writer_store import MAX_PREVIEW_LINES, WriterStoreError

SERVER_NAME = "auto-router-writer"
SERVER_VERSION = "0.3.6"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "router_capabilities",
        "description": "Report staged-writer capabilities, staging location, and available CLI worker backends.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_root": {"type": "string", "description": "Optional repository root path."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "writer_prepare",
        "description": "Freeze targets, references, and target preconditions before staged generation (no workspace writes).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_root": {"type": "string", "description": "Authorized local repository root path."},
                "targets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "Repository-relative file paths to stage.",
                },
                "question": {"type": "string", "description": "Specification/prompt for candidate generation."},
                "references": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Existing repository-relative reference files.",
                },
                "allow_existing": {"type": "boolean", "default": False},
                "idempotency_key": {"type": "string"},
            },
            "required": ["repo_root", "targets"],
            "additionalProperties": False,
        },
    },
    {
        "name": "writer_generate",
        "description": "Invoke bulk-writer worker on a prepared operation and store candidates off-checkout; returns handle only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation_id": {"type": "string"},
                "worker_backend": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["operation_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "artifact_stage",
        "description": "Stage parent-authored file contents off-checkout without calling a worker model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_root": {"type": "string"},
                "artifacts": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string"},
                            "content": {"type": "string"},
                            "language": {"type": "string"},
                        },
                        "required": ["target", "content"],
                        "additionalProperties": False,
                    },
                },
                "question": {"type": "string"},
                "allow_existing": {"type": "boolean", "default": False},
                "idempotency_key": {"type": "string"},
            },
            "required": ["repo_root", "artifacts"],
            "additionalProperties": False,
        },
    },
    {
        "name": "artifact_preview",
        "description": "Preview bounded unified diff or staged content and obtain a session-bound review challenge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "expected_digest": {"type": "string"},
                "mode": {"type": "string", "enum": ["diff", "content"], "default": "diff"},
                "target": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PREVIEW_LINES, "default": 400},
            },
            "required": ["artifact_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "artifact_approve",
        "description": "Consume a review challenge and mint a short-lived approval receipt bound to this revision.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "challenge_token": {"type": "string"},
                "expected_digest": {"type": "string"},
            },
            "required": ["artifact_id", "challenge_token", "expected_digest"],
            "additionalProperties": False,
        },
    },
    {
        "name": "artifact_reject",
        "description": "Reject a staged artifact revision without publishing anything to the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["artifact_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "artifact_apply",
        "description": "Verify approval receipt and preconditions, atomically publish staged artifacts, and return receipt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "approval_token": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["artifact_id", "approval_token"],
            "additionalProperties": False,
        },
    },
    {
        "name": "writer_status",
        "description": "Inspect lifecycle state, active revision, receipts, and last error for an operation or artifact.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "identifier": {"type": "string", "description": "Operation ID (op_...) or Artifact ID (art_...)."},
            },
            "required": ["identifier"],
            "additionalProperties": False,
        },
    },
]


class WriterMcpServer:
    """In-process & stdio JSON-RPC 2.0 MCP server wrapping WriterService."""

    def __init__(
        self,
        *,
        service: WriterService | None = None,
        dispatcher_factory: Callable[[], RouterDispatcher] | None = None,
        session_id: str | None = None,
    ) -> None:
        self.service = service or WriterService()
        self._dispatcher_factory = dispatcher_factory or RouterDispatcher
        self.session_id = session_id or f"mcp_{uuid.uuid4().hex[:12]}"

    def call_tool(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        try:
            with contextlib.redirect_stdout(sys.stderr):
                payload = self._dispatch_tool(name, args)
            return {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": False,
            }
        except WriterStoreError as exc:
            err = {"error": {"code": exc.code, "message": str(exc)}}
            return {
                "content": [{"type": "text", "text": json.dumps(err)}],
                "structuredContent": err,
                "isError": True,
            }
        except Exception as exc:
            err = {"error": {"code": "internal_error", "message": f"{type(exc).__name__}: {exc}"}}
            return {
                "content": [{"type": "text", "text": json.dumps(err)}],
                "structuredContent": err,
                "isError": True,
            }

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "router_capabilities":
            return self.service.capabilities(repo_root=args.get("repo_root"))
        if name == "writer_prepare":
            return self.service.prepare(
                repo_root=args["repo_root"],
                targets=args["targets"],
                question=args.get("question", ""),
                references=args.get("references") or (),
                allow_existing=bool(args.get("allow_existing", False)),
                idempotency_key=args.get("idempotency_key"),
            )
        if name == "writer_generate":
            return self.service.generate(
                operation_id=args["operation_id"],
                dispatcher=self._dispatcher_factory(),
                worker_backend=args.get("worker_backend"),
                idempotency_key=args.get("idempotency_key"),
            )
        if name == "artifact_stage":
            return self.service.stage_direct(
                repo_root=args["repo_root"],
                artifacts=args["artifacts"],
                question=args.get("question", ""),
                allow_existing=bool(args.get("allow_existing", False)),
                idempotency_key=args.get("idempotency_key"),
            )
        if name == "artifact_preview":
            return self.service.preview(
                artifact_id=args["artifact_id"],
                session_id=self.session_id,
                expected_digest=args.get("expected_digest"),
                mode=args.get("mode", "diff"),
                target=args.get("target"),
                offset=int(args.get("offset", 0)),
                limit=int(args.get("limit", 400)),
            )
        if name == "artifact_approve":
            return self.service.approve(
                artifact_id=args["artifact_id"],
                session_id=self.session_id,
                challenge_token=args["challenge_token"],
                expected_digest=args["expected_digest"],
            )
        if name == "artifact_reject":
            return self.service.reject(
                artifact_id=args["artifact_id"],
                reason=args.get("reason", ""),
            )
        if name == "artifact_apply":
            return self.service.apply(
                artifact_id=args["artifact_id"],
                session_id=self.session_id,
                approval_token=args["approval_token"],
                idempotency_key=args.get("idempotency_key"),
            )
        if name == "writer_status":
            return self.service.status(args["identifier"])
        raise WriterStoreError(f"Unknown tool: {name}", code="unknown_tool")

    def handle_message(self, message: Mapping[str, Any]) -> dict[str, Any] | None:
        msg_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        if msg_id is None:
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": client_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOL_DEFINITIONS}}
        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or not tool_name:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": "Missing tool name."},
                }
            tool_args = params.get("arguments") or {}
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": self.call_tool(tool_name, tool_args),
            }
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def _read_framed_message(stdin: BinaryIO) -> tuple[dict[str, Any] | None, str]:
    while True:
        line = stdin.readline()
        if not line:
            return None, "line"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                header_line = stdin.readline()
                if not header_line or header_line in (b"\r\n", b"\n"):
                    break
            body = stdin.read(length)
            return json.loads(body.decode("utf-8")), "content-length"
        return json.loads(stripped.decode("utf-8")), "line"


def _write_framed_message(stdout: BinaryIO, payload: Mapping[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if framing == "content-length":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stdout.write(header + encoded)
    else:
        stdout.write(encoded + b"\n")
    stdout.flush()


def serve_stdio(
    *,
    server: WriterMcpServer | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    assert_not_nested_worker()
    srv = server or WriterMcpServer()
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer

    while True:
        try:
            message, framing = _read_framed_message(in_stream)
        except json.JSONDecodeError as exc:
            _write_framed_message(
                out_stream,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                "line",
            )
            continue
        if message is None:
            return 0
        response = srv.handle_message(message)
        if response is not None:
            _write_framed_message(out_stream, response, framing)
