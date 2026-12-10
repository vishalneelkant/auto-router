import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from router.contracts import ExecutionKind, WorkerResult  # noqa: E402
from router.writer_mcp import WriterMcpServer, serve_stdio  # noqa: E402
from router.writer_service import WriterService  # noqa: E402
from router.writer_store import WriterStagingStore  # noqa: E402


class _FakeDispatcher:
    def execute(self, request):
        print("NOISY DEBUG LINE THAT MUST NOT LEAK TO MCP STDOUT")
        return WorkerResult(
            schema_version=1,
            request_id=request.request_id,
            capability="bulk-writer",
            execution_kind=ExecutionKind.WORKER,
            output_schema="candidate_batch",
            summary="Generated candidate helpers.",
            references=request.references,
            payload={
                "model": "gpt-6-luna",
                "worker_output": {
                    "schema_version": 1,
                    "kind": "candidate_batch",
                    "artifacts": [
                        {
                            "target": "pkg/mod_one.py",
                            "content": "def helper_one():\n    return 'SUPER_SECRET_BODY_MARKER'\n",
                            "language": "python",
                        }
                    ],
                },
            },
        )


def _send_rpc(server: WriterMcpServer, req_id: int, method: str, params: dict) -> dict:
    resp = server.handle_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    assert resp is not None
    return resp


class WriterMcpServerTests(unittest.TestCase):
    def test_mcp_end_to_end_prepare_generate_preview_approve_apply_without_body_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            (repo / "ref.py").write_text("def ref():\n    return 0\n", encoding="utf-8")

            store = WriterStagingStore(base / "staging")
            service = WriterService(store=store, telemetry_destination=base / "telemetry.jsonl")
            server = WriterMcpServer(
                service=service,
                dispatcher_factory=_FakeDispatcher,
                session_id="mcp-test-session",
            )

            init_resp = _send_rpc(server, 1, "initialize", {"protocolVersion": "2024-11-05"})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "auto-router-writer")

            list_resp = _send_rpc(server, 2, "tools/list", {})
            tool_names = {tool["name"] for tool in list_resp["result"]["tools"]}
            self.assertTrue(
                {
                    "router_capabilities",
                    "writer_prepare",
                    "writer_generate",
                    "artifact_stage",
                    "artifact_preview",
                    "artifact_approve",
                    "artifact_reject",
                    "artifact_apply",
                    "writer_status",
                }.issubset(tool_names)
            )

            caps_resp = _send_rpc(
                server,
                21,
                "tools/call",
                {"name": "router_capabilities", "arguments": {"repo_root": str(repo)}},
            )["result"]
            self.assertFalse(caps_resp["isError"])
            self.assertIn("apply", caps_resp["structuredContent"]["operations"])
            self.assertIn("copilot_cli", caps_resp["structuredContent"]["backends"])

            prep = _send_rpc(
                server,
                3,
                "tools/call",
                {
                    "name": "writer_prepare",
                    "arguments": {
                        "repo_root": str(repo),
                        "targets": ["pkg/mod_one.py"],
                        "question": "Create helper module",
                        "references": ["ref.py"],
                    },
                },
            )["result"]["structuredContent"]
            op_id = prep["operation_id"]

            gen_resp = _send_rpc(
                server,
                4,
                "tools/call",
                {"name": "writer_generate", "arguments": {"operation_id": op_id}},
            )
            gen_raw = json.dumps(gen_resp)
            # Generate returns handle/metadata only, never the full candidate body.
            self.assertNotIn("SUPER_SECRET_BODY_MARKER", gen_raw)
            art_id = gen_resp["result"]["structuredContent"]["artifact_id"]
            digest = gen_resp["result"]["structuredContent"]["content_sha256"]
            self.assertFalse((repo / "pkg" / "mod_one.py").exists())

            preview = _send_rpc(
                server,
                5,
                "tools/call",
                {"name": "artifact_preview", "arguments": {"artifact_id": art_id}},
            )["result"]["structuredContent"]
            self.assertIn("SUPER_SECRET_BODY_MARKER", preview["diff"])
            challenge = preview["review_challenge"]["challenge_token"]

            approved = _send_rpc(
                server,
                6,
                "tools/call",
                {
                    "name": "artifact_approve",
                    "arguments": {
                        "artifact_id": art_id,
                        "challenge_token": challenge,
                        "expected_digest": digest,
                    },
                },
            )["result"]["structuredContent"]

            applied = _send_rpc(
                server,
                7,
                "tools/call",
                {
                    "name": "artifact_apply",
                    "arguments": {
                        "artifact_id": art_id,
                        "approval_token": approved["approval_token"],
                    },
                },
            )["result"]["structuredContent"]
            self.assertEqual(applied["state"], "applied")
            self.assertTrue((repo / "pkg" / "mod_one.py").is_file())

            status = _send_rpc(
                server,
                8,
                "tools/call",
                {"name": "writer_status", "arguments": {"identifier": op_id}},
            )["result"]["structuredContent"]
            self.assertEqual(status["state"], "applied")
            self.assertEqual(status["receipt"]["receipt_id"], applied["receipt_id"])

    def test_stdio_framing_keeps_stdout_pure_jsonrpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            service = WriterService(store=WriterStagingStore(base / "staging"))
            server = WriterMcpServer(service=service)

            req1 = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}})
            req2_body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            req2 = f"Content-Length: {len(req2_body.encode('utf-8'))}\r\n\r\n{req2_body}"

            stdin_buf = io.BytesIO((req1 + "\n" + req2).encode("utf-8"))
            stdout_buf = io.BytesIO()
            rc = serve_stdio(server=server, stdin=stdin_buf, stdout=stdout_buf)
            self.assertEqual(rc, 0)

            output = stdout_buf.getvalue().decode("utf-8")
            self.assertIn('"id":1', output)
            self.assertIn("Content-Length:", output)
            self.assertIn('"tools"', output)


if __name__ == "__main__":
    unittest.main()
