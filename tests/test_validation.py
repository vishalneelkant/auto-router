import json
import sys
import unittest
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.validation import OutputValidationError, parse_worker_output


class OutputValidationTests(unittest.TestCase):
    def test_accepts_summary_schema(self):
        payload = {
            "schema_version": 1,
            "kind": "summary",
            "summary": "The request is routed by operation.",
            "references": ["router/policy.py"],
        }

        result = parse_worker_output(json.dumps(payload), "summary", 1000)

        self.assertEqual(result, payload)

    def test_rejects_unknown_summary_field(self):
        payload = {
            "schema_version": 1,
            "kind": "summary",
            "summary": "text",
            "references": [],
            "unexpected": True,
        }

        with self.assertRaisesRegex(OutputValidationError, "unknown fields"):
            parse_worker_output(json.dumps(payload), "summary", 1000)

    def test_accepts_candidate_code_schema(self):
        payload = {
            "schema_version": 1,
            "kind": "candidate_code",
            "content": "class Example: pass",
            "language": "python",
        }

        result = parse_worker_output(json.dumps(payload), "candidate_code", 1000)

        self.assertEqual(result["content"], "class Example: pass")

    def test_rejects_oversized_output(self):
        with self.assertRaisesRegex(OutputValidationError, "exceeds"):
            parse_worker_output("x" * 11, "summary", 10)


if __name__ == "__main__":
    unittest.main()
