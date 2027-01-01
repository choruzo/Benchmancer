"""Static checks for the LS-04 sample plan. Design only: nothing here runs inference."""

import json
import unittest
from pathlib import Path

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ls04" / "memory-plan.sample.json"
LOSSLESS = {"prefix_reuse", "slot_park_mib", "system_prefix_mib", "kv_elastic", "checkpoint"}
LOSSY = {"kv_mode"}


class SamplePlan(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def test_not_runnable_and_capped(self):
        self.assertIn("not approved", self.plan["status"])
        self.assertEqual(self.plan["fixed"]["power_cap_w"], 250)
        self.assertEqual(self.plan["fixed"]["power_cap_source"], "power1_cap")

    def test_one_factor_with_evidence(self):
        ids = [c["id"] for c in self.plan["comparisons"]]
        self.assertEqual(len(ids), len(set(ids)))
        for c in self.plan["comparisons"]:
            self.assertEqual(len(c["arms"]), 2)
            self.assertNotEqual(*c["arms"])
            self.assertNotIn(c["factor"], self.plan["fixed"])
            self.assertTrue(c["evidence"], c["id"])
            expected = "parity" if c["factor"] in LOSSLESS else "quality" if c["factor"] in LOSSY else None
            self.assertEqual(c["kind"], expected, c["id"])
            self.assertGreaterEqual(c["seeds"], 10)
            self.assertTrue(set(c["windows"]) <= {32768, 131072})

    def test_estimate_matches_plan(self):
        est = self.plan["estimate"]
        waves = sum(len(c["families"]) * c["seeds"] * 2 * len(c["windows"]) for c in self.plan["comparisons"])
        requests = sum(len(c["families"]) * c["seeds"] * 2 * len(c["windows"]) * c["sessions"] * c["turns"]
                       for c in self.plan["comparisons"])
        self.assertEqual((est["waves"], est["requests"]), (waves, requests))
        self.assertEqual(sum(r["requests"] for r in est["by_comparison"]), requests)
        self.assertAlmostEqual(est["with_50pct_margin_hours"], 1.5 * est["total_hours"], delta=0.02)


if __name__ == "__main__":
    unittest.main()
