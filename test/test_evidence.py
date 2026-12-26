import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from atc_evidence import evidence_stage, merge_ring, turn_state


class EvidenceTest(unittest.TestCase):
    def test_floor_does_not_manufacture_ready_to_merge(self):
        records = [
            {"kind": "completion", "ts": 1},
            {"kind": "verdict", "verdictKind": "reviewed-clean", "ts": 2},
        ]
        stage = evidence_stage({"state": "open"}, [], records, complete=True)
        self.assertEqual(5, stage)
        self.assertEqual("yellow", merge_ring(stage, None, False, True))
        self.assertEqual("green", merge_ring(stage, None, True, True))
        self.assertEqual("black", merge_ring(stage, True, True, True))
        self.assertEqual("light-gray", merge_ring(stage, None, False, False))
        self.assertEqual("yellow", merge_ring(stage, False, False, True))
        self.assertIsNone(merge_ring(4, True, True, True))

    def test_review_window_is_measured_from_actual_attest_times(self):
        records = [
            {"kind": "completion", "ts": 1},
            {"kind": "verdict", "verdictKind": "reviewed-clean", "ts": 100},
            {"kind": "verdict", "verdictKind": "tests-passed", "ts": 300100},
        ]
        self.assertEqual(5, evidence_stage({"state": "open"}, [], records, complete=True))
        records[-1]["ts"] += 1
        self.assertEqual(4, evidence_stage({"state": "open"}, [], records, complete=True))

    def test_activity_requires_turn_evidence(self):
        self.assertIsNone(turn_state([], complete=False))
        self.assertEqual("idle", turn_state([], complete=True))
        self.assertEqual("wait", turn_state(
            [{"startedAt": None, "endedAt": None}], complete=True))
        self.assertEqual("run", turn_state(
            [{"startedAt": 1, "endedAt": None}], complete=True))


if __name__ == "__main__":
    unittest.main()
