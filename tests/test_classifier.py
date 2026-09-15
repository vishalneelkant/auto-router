import sys
import unittest
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_DIR))

from router.classifier import ClassifierResult, DisabledClassifier, accept_classifier_result


class ClassifierExtensionTests(unittest.TestCase):
    def test_disabled_classifier_never_routes(self):
        self.assertIsNone(
            DisabledClassifier().classify(None, timeout_seconds=1)  # type: ignore[arg-type]
        )

    def test_rejects_invalid_or_low_confidence(self):
        sentinel = object()
        self.assertIsNone(
            accept_classifier_result(
                ClassifierResult(sentinel, 0.4),  # type: ignore[arg-type]
                minimum_confidence=0.8,
            )
        )
        self.assertIsNone(
            accept_classifier_result(
                ClassifierResult(sentinel, 1.1),  # type: ignore[arg-type]
                minimum_confidence=0.8,
            )
        )

    def test_accepts_high_confidence_result(self):
        sentinel = object()
        result = accept_classifier_result(
            ClassifierResult(sentinel, 0.9),  # type: ignore[arg-type]
            minimum_confidence=0.8,
        )
        self.assertIs(result, sentinel)


if __name__ == "__main__":
    unittest.main()
