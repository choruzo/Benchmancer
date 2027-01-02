"""Offline checks for the LongServe sweep audit and its published result."""

import json
import random
import re
import unittest
from pathlib import Path

from benchmancer.longcases import Case, grade, scenario
from benchmancer.longprobe import resources
from benchmancer.sweep_audit import analyze, audit_records, classify, fenced, integrate, integrate_hold, unfence

ROOT = Path(__file__).resolve().parents[1] / "results" / "longserve" / "2027-01-01"
PERIOD = 100_000_000  # 0.1 s in nanoseconds


def trace(n, power, start=1_000_000_000, jitter=0, rng=None):
    times, t = [], start
    for _ in range(n):
        times.append(t)
        t += PERIOD + (rng.randint(-jitter, jitter) if jitter else 0)
    return times, [power(i) for i in range(n)]


class Energy(unittest.TestCase):
    def test_constant_power_scales_with_duration(self):
        # The reported anomaly: similar energy for waves of different length.
        times, watts = trace(600, lambda i: 240.0)
        short = integrate(times, watts, times[10] + 37_000_000, times[10] + 37_000_000 + 1_800_000_000, PERIOD)
        long = integrate(times, watts, times[50] + 5, times[50] + 5 + 31_300_000_000, PERIOD)
        self.assertEqual(short[1]["status"], "ok")
        self.assertAlmostEqual(short[0], 240.0 * 1.8, places=9)
        self.assertAlmostEqual(long[0], 240.0 * 31.3, places=9)
        rows = [dict(ns=t, gpu_power_uw=240_000_000) for t in times]
        for start, seconds in ((times[10] + 37_000_000, 1.8), (times[50] + 5, 31.3)):
            collector = resources(rows, [], start, start + int(seconds * 1e9), 0.1)
            self.assertAlmostEqual(collector["energy_j"], 240.0 * seconds, places=9)

    def test_exact_edges_match_collector(self):
        times, watts = trace(40, lambda i: 100.0 + i)
        rows = [dict(ns=t, gpu_power_uw=int(w * 1e6)) for t, w in zip(times, watts)]
        gap = times[:10] + times[12:]
        gap_rows = rows[:10] + rows[12:]
        late = times[:5] + [times[5] + 20_000_000] + times[6:]
        cases = [
            (times, rows, times[5], times[7]),            # one sample strictly inside, two on the edges
            (times, rows, times[5] + 1, times[-1]),       # end on the last sample
            (gap, gap_rows, times[12], times[20]),        # start on a sample after a gap
            (times, rows, times[5], times[9]),
            (late, [dict(r, ns=t) for r, t in zip(rows, late)], times[4] + 1, times[9]),
        ]
        for ts, rs, start, end in cases:
            ws = [r["gpu_power_uw"] / 1e6 for r in rs]
            ours, cover = integrate(ts, ws, start, end, PERIOD)
            theirs = resources(rs, [], start, end, 0.1)
            self.assertEqual(cover["status"], theirs["energy_status"], (start, end))
            if ours is not None:
                self.assertAlmostEqual(ours, theirs["energy_j"], delta=1e-9 * theirs["energy_j"])

    def test_matches_collector_on_varying_traces(self):
        rng, checked = random.Random(7), 0
        for _ in range(50):
            times, watts = trace(400, lambda i: rng.choice((10, 180, 246, 251, 327)), jitter=4_000_000, rng=rng)
            start = rng.randint(times[2], times[200])
            end = start + rng.randint(300_000_000, 15_000_000_000)
            ours, cover = integrate(times, watts, start, end, PERIOD)
            rows = [dict(ns=t, gpu_power_uw=int(w * 1e6)) for t, w in zip(times, watts)]
            theirs = resources(rows, [], start, end, 0.1)
            self.assertEqual(cover["status"], theirs["energy_status"])
            if ours is None:
                self.assertIsNone(theirs["energy_j"])
                continue
            checked += 1
            self.assertAlmostEqual(ours, theirs["energy_j"], delta=1e-9 * theirs["energy_j"])
        self.assertGreater(checked, 25)

    def test_edge_interpolation(self):
        times, watts = [0, PERIOD, 2 * PERIOD, 3 * PERIOD], [0.0, 100.0, 100.0, 0.0]
        joules, cover = integrate(times, watts, PERIOD // 2, 5 * PERIOD // 2, PERIOD)
        # 0.05 s ramp 50→100 W, 0.1 s at 100 W, 0.05 s ramp 100→50 W.
        self.assertAlmostEqual(joules, 3.75 + 10 + 3.75)
        self.assertEqual(cover["inside"], 2)

    def test_zero_order_hold(self):
        times, watts = [0, PERIOD, 2 * PERIOD, 3 * PERIOD], [0.0, 100.0, 100.0, 0.0]
        # Holds 0 W until 0.1 s, then 100 W: from 0.05 s to 0.25 s that is 0.15 s at 100 W.
        self.assertAlmostEqual(integrate_hold(times, watts, PERIOD // 2, 5 * PERIOD // 2), 15.0)
        self.assertAlmostEqual(integrate_hold(times, watts, PERIOD, 2 * PERIOD), 10.0)

    def test_incomplete_samples_are_unavailable(self):
        times, watts = trace(100, lambda i: 200.0)
        gap = times[:40] + times[45:]
        self.assertEqual(integrate(gap, watts[:95], times[30], times[60], PERIOD)[1]["status"], "gap")
        self.assertIsNone(integrate(gap, watts[:95], times[30], times[60], PERIOD)[0])
        self.assertEqual(integrate(times, watts, times[0] - 1, times[20], PERIOD)[1]["status"], "insufficient_samples")
        self.assertEqual(integrate(times, watts, times[95], times[99] + 1, PERIOD)[1]["status"], "insufficient_samples")
        self.assertEqual(integrate(times, watts, times[5] + 1, times[6] - 1, PERIOD)[1]["status"], "insufficient_samples")
        self.assertEqual(integrate(times, watts, times[5], times[5], PERIOD)[1]["status"], "insufficient_samples")
        self.assertEqual(integrate(gap, watts[:95], times[40] + 1, times[60], PERIOD)[1]["status"], "edge_gap")
        rows = [dict(ns=t, gpu_power_uw=200_000_000) for t in gap]
        for start, end in ((times[30], times[60]), (times[40] + 1, times[60])):
            self.assertIsNone(resources(rows, [], start, end, 0.1)["energy_j"])


class Taxonomy(unittest.TestCase):
    def setUp(self):
        self.keys = {}

    def case(self, family, depth=50):
        _, records, _, _, expected = scenario(Case(family, 201, depth), {})
        asked = "T-" + re.search(r"T-([0-9A-F]{8})", records[0][2]).group(1)
        values = {}
        for position, _, block in records:
            ticket, env, key = re.search(r"registry / (\S+) / (\w+) / key=(V\d+)", block).groups()
            values[ticket.removeprefix(asked) or env] = (key, position)
        return records, expected, asked, values

    def test_lookup_and_absent_labels(self):
        records, expected, asked, values = self.case("lookup")
        label = lambda text, chosen=None: classify("lookup", text, records, expected, asked, chosen)
        self.assertEqual(label(json.dumps(expected)), "correct")
        chosen = [None]
        self.assertEqual(label(json.dumps({"key": values["staging"][0]}), chosen), "same_ticket_wrong_environment")
        self.assertEqual(chosen[0], values["staging"][1])
        self.assertEqual(label(json.dumps({"key": values["-B"][0]})), "near_match_suffix_B")
        self.assertEqual(label('{"key": "UNKNOWN"}'), "false_abstention")
        self.assertEqual(label('{"key": "V0000000"}'), "value_not_in_records")
        self.assertEqual(label(json.dumps({"key": expected["key"][1:]})), "prefix_dropped")
        self.assertEqual(label('{"value": "x"}'), "wrong_keys")
        self.assertEqual(label("key: x"), "unparseable")
        duplicate = '{"key": "V0000000", "key": %s}' % json.dumps(expected["key"])
        self.assertEqual(label(duplicate), "unparseable")
        self.assertFalse(grade(duplicate, expected)["strict"])

        records, expected, asked, values = self.case("absent", 75)
        label = lambda text: classify("absent", text, records, expected, asked)
        self.assertEqual(label('{"key": "UNKNOWN"}'), "abstained")
        self.assertEqual(label(json.dumps({"key": values["-archive"][0]})), "near_match_suffix_archive")

    def test_multi_labels(self):
        _, records, _, _, expected = scenario(Case("multi4", 301, 75), {})
        debug = dict(re.findall(r"debug / (K\d+)=(V\d+)", "".join(b for _, _, b in records)))
        self.assertEqual(classify("multi4", json.dumps(expected), records, expected, None), "correct")
        self.assertEqual(classify("multi4", json.dumps(dict(expected, K2=debug["K2"])), records, expected, None),
                         "debug_value")
        self.assertEqual(classify("multi4", json.dumps(dict(expected, K2="V1")), records, expected, None),
                         "value_not_in_records")
        dropped = {k: v[1:] for k, v in expected.items()}
        self.assertEqual(classify("multi4", json.dumps(dropped), records, expected, None), "prefix_dropped")

    def test_fences(self):
        fence = chr(96) * 3
        self.assertTrue(fenced(f'{fence}json\n{{"key": "UNKNOWN"}}\n{fence}'))
        self.assertEqual(unfence(f'{fence}\n{{"a": "b"}}\n{fence}'), '{"a": "b"}')
        self.assertFalse(fenced('{"key": "UNKNOWN"}'))
        self.assertFalse(fenced(f"{fence}json\nnot json\n{fence}"))
        self.assertFalse(fenced(f'{fence}json\n{{"key": "a", "key": "b"}}\n{fence}'))


class SyntheticRun(unittest.TestCase):
    """Drive audit_records with a small run: unequal waves at constant power."""

    def build(self, durations=(1.9, 7.4, 31.1), watts=240.0):
        times, power = trace(500, lambda i: watts)
        rows = [dict(ns=t, gpu_power_uw=int(w * 1e6), SwapFree=0, MemAvailable=1, mem_info_vram_used=1)
                for t, w in zip(times, power)]
        for r in rows[:20] + rows[-20:]:
            r["gpu_power_uw"] = 10_000_000
        plan, cases, requests, groups, start = [], [], [], [], times[25] + 3
        for i, seconds in enumerate(durations):
            wid = f"w{i:03d}-lookup-8k-d75-s{101 + i}"
            case = Case("lookup", 101 + i, 75)
            _, _, _, _, expected = scenario(case, {})
            end = start + int(seconds * 1e9)
            plan.append(dict(id=wid, family="lookup", window=8192, depth=75, seed=101 + i, lang="en",
                             reserve=512, sessions=1))
            cases.append(dict(vars(case), group=wid, expected=expected, prompt_n=7664))
            requests.append(dict(group=wid, start_ns=start, end_ns=end, text=json.dumps(expected), status="ok",
                                 truncated=False, usage=dict(completion_tokens=14), timings={},
                                 score=dict(strict=True, content=True, f1=1.0)))
            collector = resources(rows, [], start, end, 0.1)
            groups.append(dict(id=wid, valid=True, passed=1, resources=collector, sessions=[dict(
                submitted=True, seconds=seconds, ttft_s=0.5, prefill_tps=4000.0, server_decode_tps=200.0)]))
            start = end + 50_000_000
        manifest = dict(run_id="run-x", version="longserve-1", corpus_sha256="0" * 64, plan=plan,
                        sensors=dict(interval_s=0.1, power_cap_uw=250_000_000, power="power1_average",
                                     device="0x7551", mem_info_vram_total="1"))
        summary = dict(groups=groups, plan_sha256="1" * 64, status_counts={"ok": len(plan)})
        activity = [dict(ns=t + 7, in_flight=0, waiting=0) for t in times[::3]]
        return manifest, summary, cases, requests, rows, activity

    def test_energy_scales_and_checks_hold(self):
        waves, record = audit_records(*self.build(), {})
        for w, seconds in zip(waves, (1.9, 7.4, 31.1)):
            self.assertAlmostEqual(w["energy_j_independent"], 240.0 * seconds, places=6)
            self.assertAlmostEqual(w["incremental_j_before"], 230.0 * seconds, places=6)
            self.assertEqual(w["outcome"], "correct")
        self.assertEqual(record["idle"]["before_w"], 10.0)
        self.assertEqual(record["counts"]["passed"], 3)

    def test_disagreements_raise(self):
        manifest, summary, cases, requests, rows, activity = self.build()
        requests[1]["score"] = dict(strict=False, content=False, f1=0.0)
        with self.assertRaisesRegex(ValueError, "taxonomy disagrees"):
            audit_records(manifest, summary, cases, requests, rows, activity, {})
        manifest, summary, cases, requests, rows, activity = self.build()
        summary["groups"][2]["resources"] = dict(summary["groups"][0]["resources"])
        with self.assertRaisesRegex(ValueError, "energy disagreement"):
            audit_records(manifest, summary, cases, requests, rows, activity, {})
        manifest, summary, cases, requests, rows, activity = self.build()
        del rows[100:104]
        with self.assertRaisesRegex(ValueError, "coverage disagreement"):
            audit_records(manifest, summary, cases, requests, rows, activity, {})
        manifest, summary, cases, requests, rows, activity = self.build()
        rows[3]["gpu_power_uw"] = None
        with self.assertRaisesRegex(ValueError, "no_sensor"):
            audit_records(manifest, summary, cases, requests, rows, activity, {})


class Published(unittest.TestCase):
    def test_analysis_reproduces(self):
        self.assertEqual(analyze(ROOT), (ROOT / "analysis.md").read_text(encoding="utf-8"))

    def test_record_and_privacy(self):
        audit = json.loads((ROOT / "audit.json").read_text(encoding="utf-8"))
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        waves = [json.loads(line) for line in (ROOT / "waves.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(audit["counts"], dict(planned=125, submitted=125, valid=125, passed=69, status={"ok": 125}))
        self.assertEqual((manifest["receipt"]["planned_requests"], manifest["receipt"]["passed"]), (125, 69))
        self.assertEqual(manifest["hardware"]["power_cap_w"], 250.0)
        self.assertEqual(audit["sensor"]["power_cap_w"], 250.0)
        self.assertLess(audit["integration"]["max_relative_difference"], 1e-12)
        self.assertEqual(sum(w["passed"] for w in waves), 69)
        for w in waves:
            self.assertAlmostEqual(w["energy_j"], w["energy_j_independent"], delta=1e-9 * w["energy_j"])
            self.assertEqual(w["strict"], w["passed"])
            self.assertEqual(w["strict"], w["outcome"] in ("correct", "abstained") and not w["fenced"])
        self.assertEqual(audit["provenance"]["receipt"]["recorded_sha256"], manifest["receipt"]["recorded_sha256"])
        text = "\n".join(p.read_text(encoding="utf-8") for p in ROOT.iterdir())
        for private in (r"V\d{7}", r"T-[0-9A-F]{8}", r"/mnt/|/home/", "chatcmpl", r"\[REF ", '"text"',
                        r"\b0000:[0-9a-f]{2}:", r"GPU-[0-9a-f]{16}", r"127\.0\.0\.1|localhost|:80\d\d\b",
                        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-", r"run-01/", r"\.service\b"):
            self.assertIsNone(re.search(private, text), private)


if __name__ == "__main__":
    unittest.main()
