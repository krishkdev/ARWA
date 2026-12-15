import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages"))
from agent.nodes.verifier import parse_verdict


class VerdictTests(unittest.TestCase):
    def test_valid_and_deduplicated(self):
        raw = json.dumps(dict(hallucination_risk="low", confidence=0.8, cited_chunk_indices=[1, 1, 0]))
        self.assertEqual(parse_verdict(raw, 2), ("low", 0.8, [1, 0]))

    def test_invalid_or_missing_evidence(self):
        for indices in ([], [-1], [2], [True], ["0"], None):
            with self.subTest(indices=indices):
                raw = json.dumps(dict(hallucination_risk="low", confidence=0.9, cited_chunk_indices=indices))
                self.assertEqual(parse_verdict(raw, 2), ("high", 0.0, []))

    def test_malformed_output(self):
        for raw in ("not JSON", "null", "[]", "{}", '{"confidence": NaN}'):
            with self.subTest(raw=raw):
                self.assertEqual(parse_verdict(raw, 2), ("high", 0.0, []))

    def test_invalid_confidence(self):
        for score in (float("nan"), float("inf"), True, -1, 2, "0.9"):
            raw = json.dumps(dict(hallucination_risk="low", confidence=score, cited_chunk_indices=[0]))
            self.assertEqual(parse_verdict(raw, 1), ("high", 0.0, []))


if __name__ == "__main__":
    unittest.main()
