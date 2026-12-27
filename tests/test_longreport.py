"""Aggregate by observed wall time and retain unsuccessful attempts."""
import io
import json
import tempfile
import unittest
from pathlib import Path

from benchmancer import longcases as lc
from benchmancer import longhttp
from benchmancer import longreport as report
from tests.test_longhttp import DONE, event, final


class MetricsTests(unittest.TestCase):
    def test_partial_wave_and_missing_reported_rate(self):
        row = dict(rid="a", start_ns=0, end_ns=10**9, timings={"predicted_ms": 100}, status="ok",
                   score={"passed": True}, cache_expected=True, usage={"completion_tokens": 15})
        bad = dict(row, rid="b", status="timeout", submitted=True, score={"passed": False}, timings={}, usage={})
        group = dict(id="w", status="timeout", sessions=2, cache="cold")
        observed = report.group_metrics(group, [row, bad], [], [], None)
        a, b = observed["sessions"]
        self.assertTrue(a["request_valid"])
        self.assertFalse(b["request_valid"])
        self.assertIsNone(a["server_decode_tps"])
        self.assertEqual(a["completion_per_decode_s"], 150)
        self.assertEqual((observed["passed"], observed["individual_passed"]), (0, 1))
        missing = report.group_metrics(dict(group, status="not_run"), [], [], [], None)
        cell = report.cell_summary(("probe", 8192, 2, "cold", "es", "lookup", "eval"),
                                   [(observed, [row, bad]), (missing, [])])
        self.assertEqual((cell["planned_requests"], cell["attempts"], cell["valid_groups"]), (4, 2, 0))
        self.assertEqual(cell["individual_pass_rate"], .5)
        self.assertEqual((cell["observed_seconds"]["n"], cell["seconds"]["n"]), (2, 0))
        for value in (float("nan"), -1, "fast"):
            row["timings"]["predicted_per_second"] = value
            self.assertIsNone(report.session_metrics(row)["server_decode_tps"])
        row["timings"]["predicted_per_second"] = 120
        self.assertEqual(report.session_metrics(row)["server_decode_tps"], 120)

    def test_aggregate_uses_wall_time_and_real_sample_count(self):
        def row(rid, start, end, n):
            return dict(rid=rid, start_ns=start*10**9, end_ns=end*10**9, timings={}, status="ok",
                        score={"passed": True}, cache_expected=True, usage={"completion_tokens": n})
        g = dict(id="w", status="complete", sessions=2, cache="cold")
        rows = [row("a", 0, 3, 60), row("b", 1, 5, 40)]
        group = report.group_metrics(g, rows, [], [], None)
        self.assertEqual(group["aggregate_tps"], 20)
        self.assertEqual([x["throughput_tps"] for x in group["sessions"]], [20, 10])
        self.assertEqual(group["jain"], 0.9)
        rows[1]["status"] = "timeout"
        self.assertIsNone(report.group_metrics(g, rows, [], [], None)["aggregate_tps"])
        self.assertEqual(report.quantiles([1, 3, 2, None, 4])["p50"], 2)
        self.assertTrue(report.quantiles(range(999))["exploratory_p99"])
        self.assertFalse(report.quantiles(range(200))["exploratory_p95"])
        self.assertIsNone(report.ratio(0, 0))

    def test_sent_failed_and_barrier_denominators(self):
        row = dict(rid="a", start_ns=0, end_ns=10**9, timings={"draft_n": 10, "draft_n_accepted": 8},
                   status="ok", submitted=True, score={"passed": True}, cache_expected=True,
                   usage={"completion_tokens": 15})
        other = dict(row, rid="b", status="truncated", score={"passed": False}, truncated=True,
                     timings={"draft_n": 90, "draft_n_accepted": 2})
        g = dict(id="w", status="complete", sessions=2, cache="cold")
        observed = report.group_metrics(g, [row, other], [], [], None)
        self.assertEqual((observed["passed"], observed["individual_passed"]), (0, 1))
        self.assertIsNone(observed["correct_tasks_s"])
        barrier = [dict(row, rid=k, status="barrier_timeout", submitted=False, end_ns=0, usage={},
                        timings={}, score={"passed": False}) for k in ("c", "d")]
        broken = report.group_metrics(dict(g, status="barrier_timeout"), barrier, [], [], None)
        self.assertEqual(broken["attempted"], 0)
        cell = report.cell_summary(("probe", 8192, 2, "cold", "es", "lookup", "eval"),
                                   [(observed, [row, other]), (broken, barrier)])
        self.assertEqual((cell["planned_requests"], cell["attempts"], cell["observed_seconds"]["n"]), (4, 2, 2))
        self.assertEqual((cell["acceptance"], cell["observed_acceptance"]), (None, .1))

    def test_drain_extends_observation_only(self):
        row = dict(rid="a", start_ns=0, end_ns=10**9, status="client_cancel", submitted=True,
                   score={"passed": False}, cache_expected=False)
        g = dict(id="c", status="client_cancel", sessions=1, cache="cold", drain_end_ns=2*10**9)
        samples = [dict(ns=t*10**9, gpu_power_uw=1_000_000) for t in range(-1, 4)]
        measured = report.group_metrics(g, [row], samples, [], 1)
        self.assertEqual((measured["seconds"], measured["resources"]["energy_j"]), (1, 2))
        self.assertIsNone(measured["resources"]["joules_output_token"])


class DirectoryTests(unittest.TestCase):
    """Build tiny raw files without the runner or any model."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan, self.groups, self.cases, self.rows, self.traces = [], [], [], [], []

    def add(self, seed, *, missing=False):
        i = len(self.plan)
        case = lc.Case("lookup", seed, 25)
        rid = f"run/w{i}/0"
        spec = dict(id=f"w{i}", block="baseline", window=8192, sessions=1, cache="cold",
                    reserve=512, **{k: v for k, v in vars(case).items() if k != "session"})
        self.plan.append(spec)
        if missing:
            return
        start = i * 10
        self.groups.append(dict(spec, run_id="run", status="complete", history="ok", guard_events=0,
                                start_ns=start, end_ns=start+4))
        identity = dict(rid=rid, group=spec["id"], case_id=case.key, session=0)
        expected = {"key": "V1234567"}
        self.cases.append(dict(vars(case), **identity, window=8192, reserve=512, prompt_n=7680,
                               evidence=[dict(target=25, token=1920)], expected=expected))
        row = dict(identity, status="ok", start_ns=start, end_ns=start+4, submitted=True,
                   truncated=False, cache_expected=True)
        events = []
        body = event({"content": lc.canonical(expected)}) + final() + DONE
        longhttp.consume(io.BytesIO(body), row, events, iter(range(start+1, start+4)).__next__)
        row["score"] = dict(lc.grade(row["text"], expected), passed=True)
        self.rows.append(row)
        self.traces.append(dict(rid=rid, events=events))

    def report(self):
        manifest = dict(version=lc.VERSION, run_id="run", plan=self.plan, sensors=None)
        (self.root / "manifest.json").write_text(json.dumps(manifest))
        for name, items in (("groups", self.groups), ("cases", self.cases),
                            ("requests", self.rows), ("events", self.traces)):
            (self.root / (name+".jsonl")).write_text("".join(json.dumps(item)+"\n" for item in items))
        return report.summarize(self.root)

    def test_unobserved_repeat_blocks_sufficiency(self):
        for seed in range(30):
            self.add(seed)
        self.assertTrue(self.report()["lookup_by_depth"][0]["sufficient"])
        self.add(5, missing=True)
        result = self.report()
        self.assertEqual(result["missing_groups"], ["w30"])
        lookup = result["lookup_by_depth"][0]
        self.assertEqual((lookup["unique_seeds"], lookup["unsent_waves"], lookup["sufficient"]), (30, 1, False))

    def test_failure_is_timed_and_checked(self):
        self.add(1)
        row = self.rows[0]
        row.update(status="timeout", usage={}, timings={}, finish=None)
        row["score"]["passed"] = False
        self.traces[0]["events"] = self.traces[0]["events"][:1]
        self.groups[0].update(cache="observe")
        self.plan[0]["cache"] = "observe"
        with self.assertRaisesRegex(ValueError, "completed group"):
            self.report()
        self.groups[0]["status"] = "timeout"
        self.assertEqual(self.report()["cells"][0]["observed_seconds"]["n"], 1)
        self.traces[0]["events"][0][0] = 100
        with self.assertRaisesRegex(ValueError, "event trace"):
            self.report()
        row["end_ns"] = -1
        with self.assertRaisesRegex(ValueError, "request interval"):
            self.report()

    def test_barrier_never_reaches_http(self):
        self.add(1)
        row = self.rows[0]
        row.update(status="barrier_timeout", submitted=False, end_ns=0, first_ns=None, last_ns=None,
                   visible_ns=None, finish=None, text="", cache_expected=False, usage={}, timings={})
        row["score"] = dict(lc.grade("", self.cases[0]["expected"]), passed=False)
        self.traces[0]["events"] = []
        self.groups[0].update(status="barrier_timeout", end_ns=0)
        cell = self.report()["cells"][0]
        self.assertEqual((cell["attempts"], cell["observed_seconds"]["n"]), (0, 0))
        self.traces[0]["events"].append([0, "progress", 0])
        with self.assertRaisesRegex(ValueError, "without a submission"):
            self.report()

    def test_disconnect_requires_the_planned_trigger(self):
        self.add(1)
        row = self.rows[0]
        row.update(status="client_cancel", finish=None, timings={}, usage={}, text="a b c",
                   first_ns=1, visible_ns=1, last_ns=3)
        events = [[1, "content", 2], [2, "content", 2], [3, "content", 1]]
        report._check(row, self.cases[0], events, "decode")
        for trigger in (None, "prefill"):
            with self.assertRaisesRegex(ValueError, "trigger"):
                report._check(row, self.cases[0], events, trigger)


if __name__ == "__main__":
    unittest.main()
