import sys
import unittest
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.gain import normalize_token_record

BASE_EVENT = {
    "estimated_source_tokens": 1000,
    "worker_input_tokens": 100,
    "worker_output_tokens": 50,
    "returned_summary_tokens": 40,
    "model": "gpt-6-luna",
}


class ParentModelMeasurementTests(unittest.TestCase):
    def test_recorded_parent_model_is_measured(self):
        record = normalize_token_record(
            {**BASE_EVENT, "parent_model": "claude-sonnet-4.6"},
            parent_model_default="claude-opus-4.8",
        )
        self.assertEqual(record.parent_model, "claude-sonnet-4.6")
        self.assertTrue(record.parent_model_measured)

    def test_missing_parent_model_is_assumed_from_baseline(self):
        record = normalize_token_record(BASE_EVENT, parent_model_default="claude-opus-4.8")
        self.assertEqual(record.parent_model, "claude-opus-4.8")
        self.assertFalse(record.parent_model_measured)

    def test_command_line_override_counts_as_measured(self):
        record = normalize_token_record(
            BASE_EVENT, parent_model_override="gpt-6-luna", parent_model_default="x"
        )
        self.assertTrue(record.parent_model_measured)


if __name__ == "__main__":
    unittest.main()
