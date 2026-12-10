import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.contracts import ExecutionKind, FallbackResult, HostActionResult, Operation, Risk, RouteRequest, RoutingContext, WorkerResult
from router.dispatcher import (
    DispatchInputError,
    RouterDispatcher,
    _number_lines,
    build_parser,
    build_request_from_cli,
)
from router.dispatcher import main as dispatcher_main
from router.cache import RouterCache


class DispatcherTests(unittest.TestCase):
    def test_candidate_batch_runs_through_both_backends_without_writing_files(self):
        for backend in ("copilot_cli", "claude_code_cli"):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                reference = root / "reference.py"
                reference.write_text("VALUE = 0\n", encoding="utf-8")
                output = json.dumps({
                    "schema_version": 1, "kind": "candidate_batch",
                    "artifacts": [
                        {"target": "one.py", "content": "VALUE = 1\n"},
                        {"target": "two.py", "content": "VALUE = 2\n"},
                    ],
                })
                runner = mock.Mock(return_value=subprocess.CompletedProcess(
                    [], 0, stdout=output, stderr=""
                ))
                resolver = SimpleNamespace(
                    resolve_models=mock.Mock(return_value=(
                        {"max_output_tokens": 4000},
                        [{"model": "fixture-model", "backend": backend}],
                    )),
                    SYSTEM_PROMPT="Return the requested output.",
                    MAX_PROMPT_CHARS=24000,
                    build_copilot_command=lambda model, prompt: ["copilot-fixture", model, prompt],
                    validate_worker_output=lambda value: value,
                    record_metrics=mock.Mock(),
                )
                claude = SimpleNamespace(
                    build_claude_command=lambda model, prompt: ["claude-fixture", model, prompt],
                    validate_worker_output=lambda value: value,
                )
                dispatcher = RouterDispatcher(
                    cache=RouterCache(root / "cache"),
                    subprocess_runner=runner, resolver_module=resolver,
                    claude_backend_module=claude,
                    telemetry_destination=root / "telemetry.jsonl",
                )
                request = build_request_from_cli(build_parser().parse_args([
                    "execute", "--operation", "generate", "--risk", "low",
                    "--question", "Generate repetitive boilerplate matching this reference",
                    "--paths", str(reference), "--references", str(reference),
                    "--targets", "one.py", "two.py", "--expected-output", "candidate_batch",
                    "--worker-backend", backend, "--cwd", str(root),
                ]))
                result = dispatcher.execute(request)
                self.assertIsInstance(result, WorkerResult)
                self.assertEqual(result.output_schema, "candidate_batch")
                self.assertEqual(result.payload["artifact_count"], 2)
                self.assertFalse((root / "one.py").exists())
                self.assertFalse((root / "two.py").exists())
                self.assertEqual(
                    runner.call_args.args[0][0],
                    "claude-fixture" if backend == "claude_code_cli" else "copilot-fixture",
                )
                cached = dispatcher.execute(request)
                self.assertTrue(cached.payload["cache_hit"])
                self.assertEqual(runner.call_count, 1)
                event = resolver.record_metrics.call_args.args[0]
                self.assertEqual(event["profile"], "bulk-writer")
                self.assertEqual(event["operation"], "generate")
                self.assertEqual(event["worker_input_tokens"], 0)
                self.assertEqual(event["artifact_count"], 2)
                self.assertGreater(event["candidate_tokens"], 0)
                self.assertGreater(
                    event["returned_summary_tokens"], event["candidate_tokens"]
                )
                self.assertEqual(event["worker_backend"], backend)
                self.assertNotIn("estimated_primary_tokens_saved", event)

    def test_candidate_batch_rejects_bad_request_before_execution_and_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.py"
            reference.write_text("VALUE = 0\n", encoding="utf-8")
            executor = mock.Mock(return_value=(json.dumps({
                "schema_version": 1, "kind": "candidate_batch",
                "artifacts": [{"target": "one.py", "content": "VALUE = 1\n"}],
            }), "fixture-model"))
            dispatcher = RouterDispatcher(
                cache=RouterCache(root / "cache"), worker_executor=executor,
                telemetry_destination=root / "telemetry.jsonl",
            )
            arguments = [
                "execute", "--operation", "generate", "--question",
                "Generate a test matching the reference style",
                "--paths", str(reference), "--references", str(reference),
                "--cwd", str(root), "--targets",
            ]
            invalid = build_request_from_cli(build_parser().parse_args(
                arguments + ["../outside.py"]
            ))
            result = dispatcher.execute(invalid)
            self.assertIsInstance(result, FallbackResult)
            executor.assert_not_called()
            partial = build_request_from_cli(build_parser().parse_args(
                arguments + ["one.py", "two.py"]
            ))
            result = dispatcher.execute(partial)
            self.assertIsInstance(result, FallbackResult)
            self.assertEqual(result.payload["error_code"], "validation_failed")
            self.assertFalse((root / "one.py").exists())
            executor.side_effect = RuntimeError("Authentication session expired")
            failure = dispatcher.execute(partial)
            self.assertEqual(failure.payload["error_code"], "worker_failure")
            events = [
                json.loads(line) for line in
                (root / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertFalse(events[-1]["validation_failed"])

    def test_number_lines_adds_one_based_source_locations(self):
        self.assertEqual(_number_lines("first\nsecond"), "1|first\n2|second")

    def setUp(self) -> None:
        self.base_context = RoutingContext(
            repository="demo",
            cwd=r"C:\demo",
            branch="main",
            file_count=1,
            line_count=20,
            token_count=80,
            total_bytes=320,
            estimated_context_tokens=80,
            context_usage_percent=8.0,
            independent_task_count=0,
            has_reference_pattern=False,
            contains_binary=False,
            contains_sensitive_paths=False,
            explicit_context_usage=False,
            reference_count=0,
            has_uncommitted_changes=False,
            has_untracked_files=False,
        )

    def test_worker_success_and_cache_hit(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as repo:
            root = Path(repo)
            sources = []
            for index in range(3):
                source = root / f"sample{index}.py"
                source.write_text("print('hello')\n", encoding="utf-8")
                sources.append(source)

            cache = RouterCache(directory, ttl_seconds=60, max_total_bytes=100000)
            worker_output = json.dumps(
                {
                    "schema_version": 1,
                    "kind": "summary",
                    "summary": "Summarized source",
                    "references": ["sample.py:1"],
                }
            )

            executor = mock.Mock(return_value=(worker_output, "gpt-5-mini"))
            dispatcher = RouterDispatcher(
                cache=cache,
                worker_executor=executor,
                subprocess_runner=mock.Mock(),
                telemetry_destination=Path(directory) / "telemetry.jsonl",
            )

            request = self._worker_request(
                root,
                paths=sources,
                operation=Operation.READ,
                intent="Summarize this file",
            )

            first = dispatcher.execute(request)
            second = dispatcher.execute(request)
            claude_request_data = request.to_dict()
            claude_request_data["request_id"] = "req-claude"
            claude_request_data["payload"] = {
                **request.payload,
                "worker_backend": "claude_code_cli",
            }
            claude_request = RouteRequest.from_dict(claude_request_data)
            third = dispatcher.execute(claude_request)
            telemetry_events = [
                json.loads(line)
                for line in (Path(directory) / "telemetry.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]

        self.assertIsInstance(first, WorkerResult)
        self.assertEqual(first.summary, "Summarized source")
        self.assertEqual(first.payload["worker_output"]["kind"], "summary")
        self.assertTrue(first.payload["cache_hit"] is False)
        self.assertIsInstance(second, WorkerResult)
        self.assertTrue(second.payload["cache_hit"])
        self.assertIsInstance(third, WorkerResult)
        self.assertFalse(third.payload["cache_hit"])
        self.assertEqual(executor.call_count, 2)
        route_results = [
            event
            for event in telemetry_events
            if event["event_type"] == "route_result"
            and event.get("route") == "bulk-reader"
        ]
        self.assertEqual(len(route_results), 3)
        self.assertEqual(route_results[0]["model"], "gpt-5-mini")
        self.assertGreater(route_results[0]["estimated_source_tokens"], 0)
        self.assertGreater(route_results[0]["worker_input_tokens"], 0)
        self.assertGreater(route_results[0]["worker_output_tokens"], 0)
        self.assertGreater(route_results[0]["returned_summary_tokens"], 0)
        self.assertEqual(route_results[1]["worker_input_tokens"], 0)
        self.assertEqual(route_results[1]["worker_output_tokens"], 0)
        self.assertGreater(route_results[2]["worker_input_tokens"], 0)

    def test_malformed_output_returns_fallback(self):
        with tempfile.TemporaryDirectory() as repo:
            root = Path(repo)
            sources = []
            for index in range(3):
                source = root / f"sample{index}.py"
                source.write_text("print('hello')\n", encoding="utf-8")
                sources.append(source)

            dispatcher = RouterDispatcher(
                worker_executor=mock.Mock(return_value=("not json", "gpt-5-mini")),
                subprocess_runner=mock.Mock(),
                telemetry_destination=root / "telemetry.jsonl",
            )

            request = self._worker_request(
                root,
                paths=sources,
                operation=Operation.READ,
                intent="Summarize this file",
            )

            result = dispatcher.execute(request)

        self.assertIsInstance(result, FallbackResult)
        self.assertTrue(result.payload["fallback_required"])
        self.assertIn("validation failed", result.summary.lower())

    def test_timeout_returns_fallback(self):
        with tempfile.TemporaryDirectory() as repo:
            root = Path(repo)
            sources = []
            for index in range(3):
                source = root / f"sample{index}.py"
                source.write_text("print('hello')\n", encoding="utf-8")
                sources.append(source)

            def timeout_executor(*args, **kwargs):
                raise subprocess.TimeoutExpired(cmd="copilot", timeout=1)

            dispatcher = RouterDispatcher(
                worker_executor=timeout_executor,
                subprocess_runner=mock.Mock(),
                telemetry_destination=root / "telemetry.jsonl",
            )

            request = self._worker_request(
                root,
                paths=sources,
                operation=Operation.READ,
                intent="Summarize this file",
            )

            result = dispatcher.execute(request)

        self.assertIsInstance(result, FallbackResult)
        self.assertIn("timed out", result.summary.lower())

    def test_graph_host_action_payload(self):
        request = self._request(
            operation=Operation.SEARCH,
            risk=Risk.LOW,
            intent="Locate dependency impact callers graph",
            references=("src/example.py:12",),
        )

        dispatcher = RouterDispatcher(
            worker_executor=mock.Mock(),
            subprocess_runner=mock.Mock(),
        )
        decision = dispatcher.route(request)
        result = dispatcher.execute(request)

        self.assertEqual(decision.execution_kind, ExecutionKind.HOST_ACTION)
        self.assertIsInstance(result, HostActionResult)
        self.assertEqual(result.payload["action_kind"], "knowledge_graph")
        self.assertIn("suggested_operations", result.payload)
        self.assertIn("query", result.payload)
        self.assertIn("paths", result.payload)
        self.assertEqual(result.payload["availability"]["mode"], "optimistic")
        self.assertEqual(
            result.payload["availability"]["on_unavailable"],
            "use_fallback",
        )
        fallback = result.payload["fallback"]
        self.assertEqual(fallback["execution_kind"], "fallback")
        self.assertEqual(fallback["capability"], "primary-model-fallback")
        self.assertEqual(
            fallback["reason_code"],
            "knowledge_graph_unavailable",
        )
        self.assertEqual(fallback["operation"], "search")
        self.assertEqual(fallback["risk"], "low")
        self.assertEqual(fallback["references"], ["src/example.py:12"])
        self.assertTrue(fallback["guidance"])

    def test_graph_host_action_records_available_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "telemetry.jsonl"
            request = self._request(
                operation=Operation.SEARCH,
                risk=Risk.LOW,
                intent="Locate dependency impact callers graph",
            )
            dispatcher = RouterDispatcher(
                worker_executor=mock.Mock(),
                subprocess_runner=mock.Mock(),
                telemetry_destination=destination,
            )

            dispatcher.execute(request)
            events = [
                json.loads(line)
                for line in destination.read_text(encoding="utf-8").splitlines()
            ]

        route_result = next(
            event for event in events if event["event_type"] == "route_result"
        )
        self.assertEqual(route_result["host_tool_family"], "code-review-graph")
        self.assertTrue(route_result["fallback_available"])
        self.assertEqual(
            route_result["embedded_fallback_capability"],
            "primary-model-fallback",
        )
        self.assertEqual(
            route_result["embedded_fallback_trigger"],
            "host_tool_unavailable",
        )
        self.assertFalse(route_result["fallback_used"])

    def test_parallel_host_action_payload(self):
        request = self._request(
            operation=Operation.TEST,
            risk=Risk.LOW,
            independent_task_count=2,
            independent_tasks=[
                {"title": "Task 1", "instruction": "Check tests"},
                {"title": "Task 2", "instruction": "Check docs"},
            ],
            intent="Run two independent investigations",
        )

        dispatcher = RouterDispatcher(
            worker_executor=mock.Mock(),
            subprocess_runner=mock.Mock(),
        )
        result = dispatcher.execute(request)

        self.assertIsInstance(result, HostActionResult)
        self.assertEqual(result.payload["action_kind"], "parallel")
        self.assertEqual(len(result.payload["independent_tasks"]), 2)
        self.assertIn("execution_guidance", result.payload)

    def test_primary_fallback(self):
        request = self._request(
            operation=Operation.EDIT,
            risk=Risk.HIGH,
            intent="Make a precise edit",
        )

        dispatcher = RouterDispatcher(
            worker_executor=mock.Mock(),
            subprocess_runner=mock.Mock(),
        )
        result = dispatcher.execute(request)

        self.assertIsInstance(result, FallbackResult)
        self.assertTrue(result.payload["fallback_required"])
        self.assertEqual(result.capability, "primary-model-fallback")
        self.assertIn("request risk is high", result.summary.lower())

    def test_cli_executes_pre_tool_view_event_with_bulk_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.py"
            source.write_text("x='1234567'\n" * 351, encoding="utf-8")
            event_file = root / "pre-tool-event.json"
            event_file.write_text(
                json.dumps(
                    {
                        "toolName": "view",
                        "toolArgs": json.dumps({"path": str(source)}),
                    }
                ),
                encoding="utf-8",
            )
            worker_output = json.dumps(
                {
                    "schema_version": 1,
                    "kind": "summary",
                    "summary": "Summarized the blocked read.",
                    "references": ["large.py:1"],
                }
            )
            executor = mock.Mock(return_value=(worker_output, "gpt-5-mini"))
            dispatcher = RouterDispatcher(
                cache=RouterCache(
                    root / "cache",
                    ttl_seconds=60,
                    max_total_bytes=100000,
                ),
                worker_executor=executor,
                subprocess_runner=mock.Mock(),
                telemetry_destination=root / "telemetry.jsonl",
            )
            stdout = io.StringIO()

            with mock.patch(
                "router.dispatcher._build_dispatcher_from_namespace",
                return_value=dispatcher,
            ), contextlib.redirect_stdout(stdout):
                exit_code = dispatcher_main(
                    [
                        "execute",
                        "--request-file",
                        str(event_file),
                        "--question",
                        "Explain the request flow in this file.",
                    ]
                )

        result = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(result["execution_kind"], "worker")
        self.assertEqual(result["capability"], "bulk-reader")
        self.assertEqual(result["summary"], "Summarized the blocked read.")
        executor.assert_called_once()
        self.assertEqual(
            executor.call_args.args[0].payload["worker_backend"],
            "copilot_cli",
        )

    def test_cli_normalizes_claude_read_event_for_claude_backend(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.py"
            source.write_text("print('hello')\n", encoding="utf-8")
            event_file = root / "pre-tool-event.json"
            event_file.write_text(
                json.dumps(
                    {
                        "tool_name": "Read",
                        "tool_input": {"file_path": str(source)},
                    }
                ),
                encoding="utf-8",
            )
            namespace = build_parser().parse_args(
                [
                    "route",
                    "--request-file",
                    str(event_file),
                    "--question",
                    "Explain this file for the current task.",
                ]
            )

            request = build_request_from_cli(namespace)

        self.assertEqual(request.operation, Operation.READ)
        self.assertEqual(request.payload["worker_backend"], "claude_code_cli")
        self.assertEqual(request.payload["paths"], [str(source.resolve())])

    def test_cli_requires_question_for_claude_read_event(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.py"
            source.write_text("print('hello')\n", encoding="utf-8")
            event_file = Path(directory) / "pre-tool-event.json"
            event_file.write_text(
                json.dumps(
                    {
                        "tool_name": "Read",
                        "tool_input": {"file_path": str(source)},
                    }
                ),
                encoding="utf-8",
            )
            stderr = io.StringIO()

            with contextlib.redirect_stderr(stderr):
                exit_code = dispatcher_main(
                    ["route", "--request-file", str(event_file)]
                )

        self.assertEqual(exit_code, 1)
        self.assertIn("--question", stderr.getvalue())

    def test_default_executor_uses_claude_backend_for_claude_request(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.py"
            source.write_text("x='1234567'\n" * 351, encoding="utf-8")
            output = json.dumps(
                {
                    "schema_version": 1,
                    "kind": "summary",
                    "summary": "Claude summarized the file.",
                    "references": ["large.py:1"],
                }
            )
            runner = mock.Mock(
                return_value=subprocess.CompletedProcess(
                    args=["claude"],
                    returncode=0,
                    stdout=output,
                    stderr="",
                )
            )
            dispatcher = RouterDispatcher(
                cache=RouterCache(
                    root / "cache",
                    ttl_seconds=60,
                    max_total_bytes=100000,
                ),
                subprocess_runner=runner,
                telemetry_destination=root / "telemetry.jsonl",
            )
            request = build_request_from_cli(
                build_parser().parse_args(
                    [
                        "execute",
                        "--operation",
                        "read",
                        "--risk",
                        "low",
                        "--intent",
                        "Summarize the complete file.",
                        "--paths",
                        str(source),
                        "--worker-backend",
                        "claude_code_cli",
                    ]
                )
            )

            with mock.patch(
                "router.dispatcher.claude_backend.build_claude_command",
                return_value=["claude"],
            ) as command_builder, mock.patch.object(
                dispatcher._resolver, "MAX_PROMPT_CHARS", 7000
            ):
                result = dispatcher.execute(request)

        self.assertIsInstance(result, WorkerResult)
        self.assertEqual(result.summary, "Claude summarized the file.")
        self.assertGreaterEqual(command_builder.call_count, 3)
        self.assertTrue(
            all(call.args[0] == "haiku" for call in command_builder.call_args_list)
        )
        self.assertEqual(runner.call_args.args[0], ["claude"])
        self.assertEqual(
            runner.call_args.kwargs["env"]["AUTO_ROUTER_NESTED"],
            "1",
        )

    def test_cli_requires_question_for_pre_tool_view_event(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "small.py"
            source.write_text("print('hello')\n", encoding="utf-8")
            event_file = root / "pre-tool-event.json"
            event_file.write_text(
                json.dumps(
                    {
                        "toolName": "view",
                        "toolArgs": {"filePath": str(source)},
                    }
                ),
                encoding="utf-8",
            )
            stderr = io.StringIO()

            with contextlib.redirect_stderr(stderr):
                exit_code = dispatcher_main(
                    ["route", "--request-file", str(event_file)]
                )

        self.assertEqual(exit_code, 1)
        self.assertIn("--question", stderr.getvalue())

    def test_cli_reads_pre_tool_view_event_from_stdin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.py"
            source.write_text("x='1234567'\n" * 351, encoding="utf-8")
            event = {
                "toolName": "view",
                "toolArgs": json.dumps({"path": str(source)}),
            }
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROUTER_DIR / "router" / "cli.py"),
                    "route",
                    "--request-file",
                    "-",
                    "--question",
                    "Explain the request flow in this file.",
                ],
                input=json.dumps(event),
                text=True,
                capture_output=True,
                cwd=root,
                check=False,
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        route = json.loads(completed.stdout)
        self.assertEqual(route["execution_kind"], "worker")
        self.assertEqual(route["capability"]["name"], "bulk-reader")

    def test_cli_routes_vscode_read_file_event_to_bulk_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.py"
            source.write_text("x='1234567'\n" * 351, encoding="utf-8")
            for tool_name in ("read_file", "readFile"):
                with self.subTest(tool_name=tool_name):
                    completed = subprocess.run(
                        [
                            sys.executable,
                            str(ROUTER_DIR / "router" / "cli.py"),
                            "route",
                            "--request-file",
                            "-",
                            "--question",
                            "Explain the request flow in this file.",
                        ],
                        input=json.dumps(
                            {
                                "toolName": tool_name,
                                "toolArgs": {"filePath": str(source)},
                            }
                        ),
                        text=True,
                        capture_output=True,
                        cwd=root,
                        check=False,
                    )
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                    route = json.loads(completed.stdout)
                    self.assertEqual(route["capability"]["name"], "bulk-reader")

    def test_cli_rejects_unsupported_pre_tool_event(self):
        completed = subprocess.run(
            [
                sys.executable,
                str(ROUTER_DIR / "router" / "cli.py"),
                "route",
                "--request-file",
                "-",
                "--question",
                "Explain.",
            ],
            input=json.dumps({"toolName": "edit", "toolArgs": {"filePath": "a.py"}}),
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("can be routed", completed.stderr + completed.stdout)

    def test_cli_route_and_execute_from_request_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request_file = root / "request.json"
            request = self._request(
                operation=Operation.SEARCH,
                risk=Risk.LOW,
                intent="Locate dependency impact callers graph",
                references=("src/example.py:12",),
            )
            request_file.write_text(
                json.dumps(request.to_dict()),
                encoding="utf-8",
            )

            route_stdout = io.StringIO()
            with contextlib.redirect_stdout(route_stdout):
                route_code = dispatcher_main(["route", "--request-file", str(request_file)])

            execute_stdout = io.StringIO()
            with contextlib.redirect_stdout(execute_stdout):
                execute_code = dispatcher_main(["execute", "--request-file", str(request_file)])

        route_output = json.loads(route_stdout.getvalue())
        execute_output = json.loads(execute_stdout.getvalue())
        self.assertEqual(route_code, 0)
        self.assertEqual(route_output["execution_kind"], "host_action")
        self.assertEqual(execute_code, 0)
        self.assertEqual(execute_output["execution_kind"], "host_action")
        self.assertEqual(execute_output["capability"], "knowledge-graph")

    def test_cli_preserves_parallel_task_descriptions(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = dispatcher_main(
                [
                    "execute",
                    "--operation",
                    "test",
                    "--risk",
                    "low",
                    "--intent",
                    "Run independent checks",
                    "--independent-task-count",
                    "2",
                    "--independent-task",
                    "Run unit tests",
                    "--independent-task",
                    "Check documentation",
                ]
            )

        output = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(
            output["payload"]["independent_tasks"],
            ["Run unit tests", "Check documentation"],
        )

    def test_request_file_path_override_recollects_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            small = root / "small.py"
            large = root / "large.py"
            small.write_text("one line\n", encoding="utf-8")
            large.write_text("x='123456789'\n" * 400, encoding="utf-8")
            request = self._worker_request(
                root,
                paths=[small],
                operation=Operation.READ,
                intent="Summarize this file",
            )
            request_file = root / "request.json"
            request_file.write_text(json.dumps(request.to_dict()), encoding="utf-8")
            namespace = build_parser().parse_args(
                [
                    "route",
                    "--request-file",
                    str(request_file),
                    "--paths",
                    str(large),
                ]
            )

            overridden = build_request_from_cli(namespace)

        self.assertEqual(overridden.context.file_count, 1)
        self.assertEqual(overridden.context.line_count, 400)
        self.assertEqual(overridden.payload["paths"], [str(large.resolve())])

    def test_convenience_request_file_path_override_recollects_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            small = root / "small.py"
            large = root / "large.py"
            small.write_text("one line\n", encoding="utf-8")
            large.write_text("x='123456789'\n" * 400, encoding="utf-8")
            request_file = root / "request.json"
            request_file.write_text(
                json.dumps(
                    {
                        "operation": "read",
                        "risk": "low",
                        "intent": "Summarize this file",
                        "paths": [str(small)],
                    }
                ),
                encoding="utf-8",
            )
            namespace = build_parser().parse_args(
                [
                    "route",
                    "--request-file",
                    str(request_file),
                    "--paths",
                    str(large),
                ]
            )

            overridden = build_request_from_cli(namespace)

        self.assertEqual(overridden.context.line_count, 400)
        self.assertEqual(overridden.payload["paths"], [str(large.resolve())])

    def test_graph_query_operation_has_required_pattern(self):
        request = self._request(
            operation=Operation.SEARCH,
            risk=Risk.LOW,
            intent="Locate dependency impact callers graph",
            references=("src/example.py:12",),
        )
        dispatcher = RouterDispatcher(
            worker_executor=mock.Mock(),
            subprocess_runner=mock.Mock(),
        )

        result = dispatcher.execute(request)
        query_operation = result.payload["suggested_operations"][1]

        self.assertEqual(query_operation["arguments"]["pattern"], "file_summary")

    def test_graph_change_detection_autodetects_without_paths(self):
        request = self._request(
            operation=Operation.SEARCH,
            risk=Risk.LOW,
            intent="Locate dependency impact callers graph",
        )
        dispatcher = RouterDispatcher(
            worker_executor=mock.Mock(),
            subprocess_runner=mock.Mock(),
        )

        result = dispatcher.execute(request)

        self.assertIsNone(
            result.payload["suggested_operations"][0]["arguments"]["changed_files"]
        )
        self.assertEqual(result.payload["fallback"]["paths"], [])
        self.assertEqual(
            result.payload["fallback"]["query"],
            "Locate dependency impact callers graph",
        )

    def test_large_summary_worker_chunks_and_combines_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.py"
            source.write_text("x='123456789'\n" * 400, encoding="utf-8")
            completed = mock.Mock(
                returncode=0,
                stdout=json.dumps(
                    {
                        "schema_version": 1,
                        "kind": "summary",
                        "summary": "Chunk summary",
                        "references": ["large.py:1"],
                    }
                ),
                stderr="",
            )
            runner = mock.Mock(return_value=completed)
            dispatcher = RouterDispatcher(
                cache=RouterCache(
                    root / "cache",
                    ttl_seconds=60,
                    max_total_bytes=100000,
                ),
                subprocess_runner=runner,
                telemetry_destination=root / "telemetry.jsonl",
            )
            request = build_request_from_cli(
                build_parser().parse_args(
                    [
                        "execute",
                        "--operation",
                        "read",
                        "--risk",
                        "low",
                        "--intent",
                        "Summarize this file",
                        "--paths",
                        str(source),
                    ]
                )
            )

            with (
                mock.patch.object(dispatcher._resolver, "MAX_PROMPT_CHARS", 4000),
                mock.patch.object(
                    dispatcher._resolver,
                    "resolve_copilot_launcher",
                    return_value=["copilot"],
                ),
            ):
                result = dispatcher.execute(request)

        self.assertIsInstance(result, WorkerResult)
        self.assertGreater(runner.call_count, 1)
        self.assertIn("Chunk summary", result.summary)

    def _request(
        self,
        *,
        operation: Operation,
        risk: Risk,
        intent: str | None = None,
        references: tuple[str, ...] = (),
        independent_task_count: int = 0,
        independent_tasks: list[object] | None = None,
    ) -> RouteRequest:
        payload: dict[str, object] = {}
        if independent_tasks is not None:
            payload["independent_tasks"] = independent_tasks
        return RouteRequest(
            schema_version=1,
            request_id="req-1",
            operation=operation,
            risk=risk,
            context=RoutingContext(
                repository="demo",
                cwd=r"C:\demo",
                branch="main",
                file_count=1,
                line_count=20,
                token_count=80,
                total_bytes=320,
                estimated_context_tokens=80,
                context_usage_percent=8.0,
                independent_task_count=independent_task_count,
                has_reference_pattern=bool(references),
                contains_binary=False,
                contains_sensitive_paths=False,
                explicit_context_usage=False,
                reference_count=len(references),
                has_uncommitted_changes=False,
                has_untracked_files=False,
            ),
            references=references,
            payload=payload,
            intent=intent,
        )

    def _worker_request(
        self,
        root: Path,
        *,
        paths: list[Path],
        operation: Operation,
        intent: str,
    ) -> RouteRequest:
        return RouteRequest(
            schema_version=1,
            request_id="req-worker",
            operation=operation,
            risk=Risk.LOW,
            context=RoutingContext(
                repository="demo",
                cwd=str(root),
                branch="main",
                file_count=len(paths),
                line_count=20,
                token_count=1000,
                total_bytes=4000,
                estimated_context_tokens=1000,
                context_usage_percent=100.0,
                independent_task_count=0,
                has_reference_pattern=False,
                contains_binary=False,
                contains_sensitive_paths=False,
                explicit_context_usage=False,
                reference_count=1,
                has_uncommitted_changes=False,
                has_untracked_files=False,
            ),
            references=("sample.py:1",),
            payload={"paths": [str(path) for path in paths]},
            intent=intent,
        )


if __name__ == "__main__":
    unittest.main()
