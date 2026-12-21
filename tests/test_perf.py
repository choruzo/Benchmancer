"""M08: code efficiency and resource regressions.

Allocation checks are deterministic and always run. Wall-clock checks need a
quiet host and only run with BENCHMANCER_PERF_TESTS=1.
"""

import os
import unittest
from pathlib import Path

from benchmancer import perf
from benchmancer.perf import BY_NAME, CASES, Sandbox, compare, evaluate, verdict

LOCAL = Sandbox("local")
PINNED = "c3d6eaa52b0be11d9baf13dda6639008e3a2beaa2ddb488cd53ddc8f180b1422"
TELEMETRY = Path(__file__).resolve().parents[1] / "results/2026-12-21/qwen4/telemetry.json"


def sample(times, peaks, output="x", rss=10000):
    return {"times_ns": times, "alloc_peaks": peaks, "output": output, "rss_kib": rss}


class Inventory(unittest.TestCase):
    def test_cases(self):
        self.assertGreaterEqual(len(CASES), 10)
        self.assertEqual(len(BY_NAME), len(CASES))
        self.assertEqual(perf.suite_digest(), PINNED)
        for case in CASES:
            self.assertEqual(len(case.sizes), 3, case.name)
            self.assertEqual(list(case.sizes), sorted(case.sizes))
            self.assertIn(case.expect, ("time", "alloc", "both"))

    def test_references_and_controls_agree_on_the_gate(self):
        self.assertEqual(perf.main(["check"]), 0)


class Statistics(unittest.TestCase):
    def test_noise_band_from_the_aa_repeat(self):
        ref = sample([100, 102, 98], [1000, 1000, 1000])
        again = sample([101, 99, 100], [1000, 1000, 1000])
        self.assertFalse(compare(ref, again, sample([110, 112, 111], [1000] * 3))["time_regression"])
        slow = compare(ref, again, sample([200, 210, 190], [1000] * 3))
        self.assertTrue(slow["time_regression"])
        self.assertEqual(slow["time_ratio"], 2.0)
        noisy = compare(sample([100, 300, 100], [1000] * 3), sample([100, 100, 100], [1000] * 3),
                        sample([200, 200, 200], [1000] * 3))
        self.assertEqual(noisy["time_noise"], 2.0)
        self.assertFalse(noisy["time_regression"])  # inside a noise band of 3 × 200 %
        fast = compare(ref, again, sample([40, 41, 39], [1000] * 3))
        self.assertTrue(fast["time_improvement"])

    def test_allocation_needs_ratio_and_absolute_size(self):
        ref = sample([100] * 3, [1000] * 3)
        tiny = compare(ref, ref, sample([100] * 3, [5000] * 3))
        self.assertFalse(tiny["alloc_regression"])  # 5x, but only 4 KB more
        big = compare(sample([100] * 3, [100_000] * 3), sample([100] * 3, [100_000] * 3),
                      sample([100] * 3, [200_000] * 3))
        self.assertTrue(big["alloc_regression"])
        self.assertEqual(big["alloc_bytes"], 100_000)

    def test_failed_measurements_are_not_comparable(self):
        ref = sample([100] * 3, [1000] * 3)
        self.assertEqual(compare(ref, ref, {"error": "timeout"}), {"comparable": False, "reason": "timeout"})
        self.assertFalse(compare({"error": "x"}, ref, ref)["comparable"])

    def test_growth_is_a_ratio_not_a_class(self):
        runs = [sample([10] * 3, [1]), sample([40] * 3, [1]), {"error": "timeout"}]
        self.assertEqual(perf.growth(runs, (1, 2, 4)), [4.0, None])


class Measurements(unittest.TestCase):
    def test_barrel_list_equal_results_different_temporary_allocations(self):
        case = BY_NAME["barrel-delete"]
        control = evaluate(case, case.control, LOCAL, sizes=(20000,), repeats=3, label="control")
        self.assertTrue(control["eligible"])
        finding = control["comparisons"][0]
        self.assertTrue(finding["equivalent_output"])
        self.assertTrue(finding["alloc_regression"])
        self.assertGreater(finding["alloc_ratio"], 50)
        self.assertEqual(verdict(control)["alloc"], "regression")

    def test_reference_against_itself_is_within_noise(self):
        for name in ("barrel-delete", "top-k", "interval-union"):
            case = BY_NAME[name]
            record = evaluate(case, case.reference, LOCAL, sizes=case.sizes[:1], repeats=3, label="reference")
            finding = record["comparisons"][0]
            self.assertFalse(finding["alloc_regression"], name)
            self.assertLess(abs(finding["alloc_ratio"] - 1), 0.05, name)

    def test_allocation_wasting_controls_are_flagged(self):
        for case in CASES:
            if case.expect in ("alloc", "both") and case.name != "barrel-delete":
                record = evaluate(case, case.control, LOCAL, sizes=case.sizes[:1], repeats=3, label="control")
                self.assertEqual(verdict(record)["alloc"], "regression", case.name)
                self.assertTrue(verdict(record)["equivalent_output"], case.name)

    def test_functional_gate_blocks_resource_comparison(self):
        case = BY_NAME["dedupe-order"]
        wrong = "def dedupe(items):\n    return sorted(set(items))\n"
        record = evaluate(case, wrong, LOCAL, repeats=3)
        self.assertFalse(record["eligible"])
        self.assertEqual(record["comparisons"], [])
        self.assertGreater(record["gate"]["mismatches"], 0)
        self.assertEqual(verdict(record), {"functional": "fail", "time": None, "alloc": None,
                                           "equivalent_output": None})

    def test_resource_limits_protect_the_host(self):
        case = BY_NAME["dedupe-order"]
        tight = Sandbox("local", limits={"address_space_mib": 256, "cpu_s": 1, "wall_s": 5})
        hog = "def dedupe(items):\n    if len(items) > 100:\n        bytearray(2 ** 31)\n    return list(dict.fromkeys(items))\n"
        self.assertIn("error", perf.measure(case, hog, 500, tight, repeats=3))
        spin = "def dedupe(items):\n    while len(items) > 100:\n        pass\n    return list(dict.fromkeys(items))\n"
        self.assertIn("error", perf.measure(case, spin, 500, tight, repeats=3))
        gate = perf.gate(case, hog, tight)
        self.assertEqual(len(gate["digests"]), len(perf.GATE_SIZES) * len(perf.GATE_SEEDS))


class Reporting(unittest.TestCase):
    def test_report_keeps_dimensions_separate_and_excludes_other_hosts(self):
        case = BY_NAME["top-k"]
        record = evaluate(case, case.control, LOCAL, sizes=case.sizes[:1], repeats=3, label="control")
        wrong = evaluate(BY_NAME["dedupe-order"], "def dedupe(items):\n    return items\n", LOCAL, repeats=3)
        other = dict(record, host=dict(record["host"], cpu="other"))
        text = perf.report([record, wrong, other], perf.energy_coverage(TELEMETRY))
        self.assertIn("| top-k | control | pass |", text)
        self.assertIn("| dedupe-order | candidate | fail | — |", text)
        self.assertIn("Excluidos por host o versión distintos: 1 registros.", text)
        self.assertIn("Intentos con muestras de energía: ", text)
        self.assertNotIn("score", text.lower())

    def test_energy_coverage(self):
        coverage = perf.energy_coverage(TELEMETRY)
        self.assertEqual(coverage["attempts"], 100)
        self.assertLess(coverage["with_energy"], coverage["attempts"])


@unittest.skipUnless(os.getenv("BENCHMANCER_PERF_TESTS"), "needs a quiet host: set BENCHMANCER_PERF_TESTS=1")
class WallClock(unittest.TestCase):
    def test_every_control_is_a_time_regression_at_its_largest_size(self):
        for case in CASES:
            record = evaluate(case, case.control, LOCAL, sizes=case.sizes[-1:], repeats=5, label="control")
            self.assertEqual(verdict(record)["time"], "regression", case.name)

    def test_reference_aa_is_not_a_time_regression(self):
        for case in CASES:
            record = evaluate(case, case.reference, LOCAL, sizes=case.sizes[-1:], repeats=5, label="reference")
            self.assertNotEqual(verdict(record)["time"], "regression", case.name)


if __name__ == "__main__":
    unittest.main()
