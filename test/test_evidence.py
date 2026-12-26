import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from atc_evidence import evidence_stage


class EvidenceTest(unittest.TestCase):
    def test_review_window_is_measured_from_actual_attest_times(self):
        records = [
            {"kind": "completion", "ts": 1},
            {"kind": "verdict", "verdictKind": "reviewed-clean", "ts": 100},
            {"kind": "verdict", "verdictKind": "tests-passed", "ts": 300100},
        ]
        self.assertEqual(5, evidence_stage({"state": "open"}, [], records, complete=True))
        records[-1]["ts"] += 1
        self.assertEqual(4, evidence_stage({"state": "open"}, [], records, complete=True))


if __name__ == "__main__":
    unittest.main()
