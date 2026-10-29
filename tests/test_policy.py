import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.context import ContextCollector
from router.contracts import Operation, Risk, RoutingContext, RouteRequest
from router.policy import DeterministicPolicyRouter, PolicyRouterConfig
from router.registry import CapabilityRegistry


class PolicyRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = CapabilityRegistry.from_default()
        self.router = DeterministicPolicyRouter(
            self.registry,
            config=PolicyRouterConfig(minimum_confidence=0.6),
        )

    def test_context_estimates_usage_and_hashes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            sample = root / "sample.txt"
            sample.write_text("abcd", encoding="utf-8")

            collector = ContextCollector(default_context_window_tokens=100)
            with mock.patch("router.context._collect_git_state", return_value=("main", False, False)):
                collected = collector.collect(
                    [sample],
                    repository="demo",
                    cwd=root,
                    references=["src/sample.py:4"],
                )

        self.assertEqual(collected.routing_context.file_count, 1)
        self.assertEqual(collected.routing_context.token_count, 1)
        self.assertEqual(collected.routing_context.context_usage_percent, 1.0)
        self.assertTrue(collected.routing_context.explicit_context_usage is False)
        self.assertTrue(collected.routing_context.has_reference_pattern)
        self.assertEqual(
            collected.content_hashes[0],
            hashlib.sha256(b"abcd").hexdigest(),
        )

    def test_context_detects_binary_and_sensitive_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            binary_file = root / "payload.bin"
            binary_file.write_bytes(b"\x00\x01\x02")
            sensitive_file = root / ".env"
            sensitive_file.write_text("SECRET=value", encoding="utf-8")

            collector = ContextCollector(default_context_window_tokens=100)
            with mock.patch("router.context._collect_git_state", return_value=("main", False, False)):
                collected = collector.collect(
                    [binary_file, sensitive_file],
                    repository="demo",
                    cwd=root,
                )

        file_map = {file.path: file for file in collected.files}
        self.assertTrue(collected.routing_context.contains_binary)
        self.assertTrue(collected.routing_context.contains_sensitive_paths)
        self.assertTrue(file_map[str(binary_file.resolve(strict=False))].contains_binary)
        self.assertTrue(file_map[str(sensitive_file.resolve(strict=False))].contains_sensitive_paths)
        self.assertIsNone(file_map[str(sensitive_file.resolve(strict=False))].content_hash)

    @unittest.skipIf(sys.platform == "win32", "Windows paths are case-insensitive")
    def test_context_preserves_case_distinct_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            upper = root / "Foo.py"
            lower = root / "foo.py"
            upper.write_text("upper\n", encoding="utf-8")
            lower.write_text("lower\n", encoding="utf-8")

            collector = ContextCollector(default_context_window_tokens=100)
            with mock.patch(
                "router.context._collect_git_state",
                return_value=("main", False, False),
            ):
                collected = collector.collect([upper, lower], repository="demo", cwd=root)

        self.assertEqual(collected.routing_context.file_count, 2)

    def test_routes_large_read_to_bulk_reader(self):
        request = self._request(
            Operation.READ,
            Risk.LOW,
            file_count=3,
            line_count=42,
            token_count=1000,
            intent="Summarize these files",
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "bulk-reader")
        self.assertEqual(decision.payload["reason_code"], "bulk_reader_large_context")
        self.assertIn("confidence", decision.payload)
        self.assertIn("explanation", decision.payload)

    def test_keeps_small_multifile_read_on_primary_model(self):
        request = self._request(
            Operation.READ,
            Risk.LOW,
            file_count=3,
            line_count=42,
            token_count=999,
            intent="Summarize these files",
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "primary-model-fallback")

    def test_routes_repetitive_generate_with_references_to_bulk_writer(self):
        request = self._request(
            Operation.GENERATE,
            Risk.MEDIUM,
            file_count=1,
            line_count=24,
            token_count=180,
            references=("src/reference.py:12",),
            intent="Generate repetitive boilerplate from this reference",
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "bulk-writer")
        self.assertEqual(decision.payload["reason_code"], "bulk_writer_repetitive_generate")

    def test_dirty_worktree_does_not_block_review_only_bulk_writer(self):
        request = self._request(
            Operation.GENERATE,
            Risk.LOW,
            file_count=1,
            line_count=24,
            token_count=180,
            references=("src/reference.py:12",),
            has_uncommitted_changes=True,
            has_untracked_files=True,
            intent="Generate repetitive boilerplate from this reference",
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "bulk-writer")

    def test_documented_reference_style_generation_routes_to_writer(self):
        request = self._request(
            Operation.GENERATE,
            Risk.LOW,
            file_count=1,
            line_count=24,
            token_count=180,
            references=("src/reference.py:12",),
            intent="Generate a test matching the reference style",
        )
        self.assertEqual(self.router.route(request).capability.name, "bulk-writer")

    def test_writer_requires_references_and_does_not_execute_tests_or_edits(self):
        for operation, references in (
            (Operation.GENERATE, ()),
            (Operation.TEST, ("src/reference.py:12",)),
            (Operation.EDIT, ("src/reference.py:12",)),
        ):
            with self.subTest(operation=operation):
                request = self._request(
                    operation,
                    Risk.LOW,
                    file_count=1,
                    line_count=24,
                    token_count=180,
                    references=references,
                    intent="Generate repetitive boilerplate from this reference",
                )
                self.assertNotEqual(
                    self.router.route(request).capability.name, "bulk-writer"
                )

    def test_writer_rejects_architectural_generation_even_with_small_references(self):
        request = self._request(
            Operation.GENERATE, Risk.LOW,
            file_count=1, line_count=24, token_count=180,
            references=("src/reference.py:12",),
            intent="Generate repetitive boilerplate for a system-wide concurrency redesign across the repository",
        )
        self.assertNotEqual(self.router.route(request).capability.name, "bulk-writer")

    def test_routes_structural_analysis_to_knowledge_graph(self):
        request = self._request(
            Operation.SEARCH,
            Risk.LOW,
            file_count=1,
            line_count=18,
            token_count=40,
            intent="Find caller dependency impact relationships",
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "knowledge-graph")
        self.assertEqual(
            decision.payload["reason_code"],
            "knowledge_graph_structural_analysis",
        )

    def test_routes_independent_tasks_to_parallel_agents_and_test_falls_back(self):
        test_request = self._request(
            Operation.TEST,
            Risk.LOW,
            file_count=1,
            line_count=20,
            token_count=60,
            intent="Run the tests",
        )
        parallel_request = self._request(
            Operation.TEST,
            Risk.LOW,
            file_count=1,
            line_count=20,
            token_count=60,
            independent_task_count=2,
            intent="Run these two independent tests",
        )

        fallback_decision = self.router.route(test_request)
        parallel_decision = self.router.route(parallel_request)

        self.assertEqual(fallback_decision.capability.name, "primary-model-fallback")
        self.assertEqual(fallback_decision.payload["reason_code"], "test_execution_fallback")
        self.assertEqual(parallel_decision.capability.name, "parallel-agents")
        self.assertEqual(
            parallel_decision.payload["reason_code"],
            "parallel_agents_independent_tasks",
        )

    def test_dirty_worktree_does_not_block_parallel_test_tasks(self):
        request = self._request(
            Operation.TEST,
            Risk.LOW,
            file_count=1,
            line_count=20,
            token_count=60,
            independent_task_count=2,
            has_uncommitted_changes=True,
            has_untracked_files=True,
            intent="Run these two independent tests",
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "parallel-agents")

    def test_routes_high_risk_and_sensitive_requests_to_primary_fallback(self):
        high_risk_request = self._request(
            Operation.EDIT,
            Risk.HIGH,
            file_count=1,
            line_count=12,
            token_count=30,
            intent="Make a precise edit",
        )
        sensitive_request = self._request(
            Operation.READ,
            Risk.LOW,
            file_count=1,
            line_count=12,
            token_count=30,
            contains_sensitive_paths=True,
            intent="Inspect the env file",
        )

        high_risk_decision = self.router.route(high_risk_request)
        sensitive_decision = self.router.route(sensitive_request)

        self.assertEqual(high_risk_decision.capability.name, "primary-model-fallback")
        self.assertEqual(high_risk_decision.payload["reason_code"], "high_risk_fallback")
        self.assertEqual(sensitive_decision.capability.name, "primary-model-fallback")
        self.assertEqual(
            sensitive_decision.payload["reason_code"],
            "sensitive_context_fallback",
        )

    def test_routes_low_confidence_to_primary_fallback(self):
        request = self._request(
            Operation.GENERATE,
            Risk.LOW,
            file_count=1,
            line_count=30,
            token_count=120,
            references=("src/reference.py:7",),
            intent="Generate repetitive boilerplate",
            payload={"confidence": 0.2},
        )

        decision = self.router.route(request)

        self.assertEqual(decision.capability.name, "primary-model-fallback")
        self.assertEqual(decision.payload["reason_code"], "low_confidence_fallback")
        self.assertLess(decision.payload["confidence"], 0.6)

    def _request(
        self,
        operation: Operation,
        risk: Risk,
        *,
        file_count: int,
        line_count: int,
        token_count: int,
        references: tuple[str, ...] = (),
        independent_task_count: int = 0,
        contains_sensitive_paths: bool = False,
        contains_binary: bool = False,
        has_uncommitted_changes: bool = False,
        has_untracked_files: bool = False,
        intent: str | None = None,
        payload: dict[str, object] | None = None,
    ) -> RouteRequest:
        context = RoutingContext(
            repository="demo",
            cwd=r"C:\demo",
            branch="main",
            file_count=file_count,
            line_count=line_count,
            token_count=token_count,
            total_bytes=token_count * 4,
            estimated_context_tokens=token_count,
            context_usage_percent=round(token_count / 1000 * 100, 2),
            independent_task_count=independent_task_count,
            has_reference_pattern=bool(references),
            contains_binary=contains_binary,
            contains_sensitive_paths=contains_sensitive_paths,
            explicit_context_usage=False,
            reference_count=len(references),
            has_uncommitted_changes=has_uncommitted_changes,
            has_untracked_files=has_untracked_files,
        )
        return RouteRequest(
            schema_version=1,
            request_id="req-1",
            operation=operation,
            risk=risk,
            context=context,
            references=references,
            payload=payload or {},
            intent=intent,
        )


if __name__ == "__main__":
    unittest.main()
