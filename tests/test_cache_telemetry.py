import json
import sys
import tempfile
import unittest
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.cache import RouterCache
from router.telemetry import record_route_result, sanitize_event_payload


class CacheTelemetryTests(unittest.TestCase):
    def cache_arguments(self):
        return {
            "schema_version": 1,
            "capability_version": 1,
            "request_metadata": {
                "operation": "read",
                "capability": "bulk-reader",
            },
            "repository_identity": {"repository": "demo"},
            "commit_marker": "abc123",
            "content_hashes": {"sample.py": "deadbeef"},
        }

    def test_cache_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = RouterCache(directory, ttl_seconds=60, max_total_bytes=100000)
            metadata = cache.store(
                {"summary": "validated result"},
                **self.cache_arguments(),
            )
            result = cache.lookup(**self.cache_arguments())

        self.assertIsNotNone(metadata)
        self.assertIsNotNone(result)
        self.assertEqual(result.value["summary"], "validated result")
        self.assertEqual(result.metadata.cache_state, "hit")

    def test_cache_accepts_validated_candidate_content(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = RouterCache(directory, ttl_seconds=60, max_total_bytes=100000)
            cache.store(
                {
                    "schema_version": 1,
                    "kind": "candidate_code",
                    "content": "class Generated: pass",
                },
                **self.cache_arguments(),
            )
            result = cache.lookup(**self.cache_arguments())

        self.assertEqual(result.value["content"], "class Generated: pass")

    def test_sensitive_request_bypasses_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = RouterCache(directory, ttl_seconds=60, max_total_bytes=100000)
            metadata = cache.store(
                {"summary": "do not persist"},
                sensitive=True,
                **self.cache_arguments(),
            )

            self.assertIsNone(metadata)
            self.assertEqual(list(Path(directory).rglob("*.json")), [])

    def test_telemetry_redacts_sensitive_fields(self):
        sanitized, redacted = sanitize_event_payload(
            {
                "route": "bulk-reader",
                "prompt": "private source",
                "nested": {"access_token": "secret"},
            }
        )

        self.assertEqual(sanitized["route"], "bulk-reader")
        self.assertEqual(sanitized["prompt"], "[redacted]")
        self.assertEqual(sanitized["nested"]["access_token"], "[redacted]")
        self.assertTrue(redacted)

    def test_records_versioned_route_event(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "telemetry.jsonl"
            success = record_route_result(
                destination=destination,
                route="bulk-reader",
                success=True,
                duration_ms=12,
            )
            event = json.loads(destination.read_text(encoding="utf-8"))

        self.assertTrue(success)
        self.assertEqual(event["event_type"], "route_result")
        self.assertEqual(event["route"], "bulk-reader")


if __name__ == "__main__":
    unittest.main()
