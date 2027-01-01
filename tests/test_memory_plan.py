"""Static checks for the LS-04 sample plan. Design only: nothing here runs inference."""

import json
import unittest
from pathlib import Path

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ls04" / "memory-plan.sample.json"
LOSSLESS = {"prefix_reuse", "slot_park_mib"}
LOSSY = {"kv_mode"}
FACTOR_KEYS = {"kv_mode": {"TINTERO_QWEN4_KV"}, "prefix_reuse": {"TINTERO_QWEN4_PREFIX"},
               "slot_park_mib": {"TINTERO_QWEN4_SLOT_PARK_MIB"}}


def hours(c, a):
    """Recompute one comparison's wave seconds per window from the recorded assumptions."""
    out = {}
    for w in c["windows"]:
        s = c["sessions"]
        first = s * (a["ttft_s"][str(w)] + a["decode_s_per_session"])
        cached = s * (a["cached_turn_s_per_session"] + a["decode_s_per_session"])
        arm = []
        for spec in c["arms"]:
            # Without reuse, or with park 0 (4 cache slots for 8 sessions), later turns pay full prefill.
            full = ((c["factor"] == "prefix_reuse" and spec["env"].get("TINTERO_QWEN4_PREFIX") == "0")
                    or (c["factor"] == "slot_park_mib" and spec["env"].get("TINTERO_QWEN4_SLOT_PARK_MIB") == "0"))
            arm.append(first + (c["turns"] - 1) * (first if full else cached) + a["margin_s_per_wave"])
        n = len(c["families"]) * len(c["depths"]) * c["seeds"]
        out[w] = n * (c["repeats"]["A"] * arm[0] + c["repeats"]["B"] * arm[1])
    return out


class SamplePlan(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def test_not_runnable_and_capped(self):
        self.assertIn("not approved", self.plan["status"])
        self.assertEqual(self.plan["fixed"]["power_cap_w"], 250)
        self.assertEqual(self.plan["fixed"]["power_cap_source"], "power1_cap")
        self.assertTrue(any("250 W" in rule for rule in self.plan["stop"]))

    def test_one_factor_with_evidence(self):
        ids = [c["id"] for c in self.plan["comparisons"]]
        self.assertEqual(len(ids), len(set(ids)))
        for c in self.plan["comparisons"]:
            a, b = c["arms"]
            self.assertNotEqual(a["env"], b["env"])
            self.assertEqual(a["env"].keys(), b["env"].keys(), c["id"])
            differing = {k for k in a["env"] if a["env"][k] != b["env"][k]}
            self.assertEqual(differing, FACTOR_KEYS[c["factor"]], c["id"])
            self.assertTrue(c["evidence"], c["id"])
            expected = "parity" if c["factor"] in LOSSLESS else "quality" if c["factor"] in LOSSY else None
            self.assertEqual(c["kind"], expected, c["id"])
            self.assertGreaterEqual(c["seeds"], 10)
            self.assertTrue(c["depths"])
            self.assertTrue(set(c["windows"]) <= {32768, 131072})
            if c["kind"] == "parity":
                self.assertGreaterEqual(min(c["repeats"].values()), 2, "parity needs A/A and B/B repeats")

    def test_engine_preconditions(self):
        plans = {c["id"]: c for c in self.plan["comparisons"]}
        park = plans["park-0-on"]
        for arm in park["arms"]:
            self.assertGreater(int(arm["env"]["TINTERO_QWEN4_CACHE_SLOTS"]),
                               int(self.plan["fixed"]["env"]["TINTERO_QWEN4_BATCH"]))
        self.assertGreater(park["sessions"], int(self.plan["fixed"]["env"]["TINTERO_QWEN4_BATCH"]))
        self.assertTrue(all(arm["env"]["TINTERO_QWEN4_BATCH_TRACE"] == "1" for arm in park["arms"]))
        self.assertTrue(any("blocked" in rule for rule in park["preconditions"]))
        self.assertNotIn("sysprefix-off-on", plans)
        self.assertIn("system_prefix", self.plan["excluded"])
        self.assertEqual(self.plan["fixed"]["env"]["TINTERO_QWEN4_PREFIX"], "1")

    def test_estimate_matches_plan(self):
        est, a = self.plan["estimate"], self.plan["assumptions"]
        rows = {(r["id"], r["window"]): r for r in est["by_comparison"]}
        total = 0.0
        for c in self.plan["comparisons"]:
            for w, secs in hours(c, a).items():
                row = rows.pop((c["id"], w))
                self.assertAlmostEqual(row["hours"], secs / 3600, delta=0.006)
                n = len(c["families"]) * len(c["depths"]) * c["seeds"]
                self.assertEqual(row["waves"], n * sum(c["repeats"].values()))
                self.assertEqual(row["requests"], row["waves"] * c["sessions"] * c["turns"])
                total += secs
        self.assertFalse(rows)
        self.assertEqual(est["waves"], sum(r["waves"] for r in est["by_comparison"]))
        self.assertEqual(est["requests"], sum(r["requests"] for r in est["by_comparison"]))
        starts = len(self.plan["order"]["blocks"]) * len(self.plan["comparisons"])
        self.assertEqual(est["engine_starts"], starts)
        self.assertAlmostEqual(est["total_hours"], (total + starts * a["engine_start_s"]) / 3600, delta=0.006)
        self.assertAlmostEqual(est["with_margin_hours"], a["margin_factor"] * est["total_hours"], delta=0.02)


if __name__ == "__main__":
    unittest.main()
