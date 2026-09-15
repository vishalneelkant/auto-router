import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import router_gain


class RouterGainTests(unittest.TestCase):
    def test_aggregates_estimated_savings(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "metrics.jsonl"
            metrics_file.write_text(
                json.dumps(
                    {
                        "estimated_source_tokens": 1000,
                        "worker_input_tokens": 1000,
                        "worker_output_tokens": 100,
                        "estimated_primary_tokens_saved": 900,
                        "estimated_total_token_change": 200,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            output = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                ["router_gain.py", "--metrics-file", str(metrics_file)],
            ), redirect_stdout(output):
                exit_code = router_gain.main()

            self.assertEqual(exit_code, 0)
            self.assertIn("Estimated primary saved:      900", output.getvalue())
            self.assertIn("Estimated primary reduction:  90.00%", output.getvalue())
            self.assertIn("Estimated total token change: +200", output.getvalue())

    def test_reads_empty_metrics_file(self):
        with tempfile.TemporaryDirectory() as directory:
            metrics_file = Path(directory) / "missing.jsonl"
            self.assertEqual(router_gain.read_events(metrics_file), [])


if __name__ == "__main__":
    unittest.main()
