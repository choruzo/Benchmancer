"""Offline regressions for the long-context serving protocol."""
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from benchmancer import longcases as lc
from benchmancer import longhttp as http
from benchmancer import longreport as report
from benchmancer import longserve as ls

from tests.test_longcases import Codec, fixtures
from tests.test_longhttp import DONE, event, final


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.corpus = fixtures(Path(tmp.name) / "corpus")
        # Scope the alternate digest to these synthetic fixtures.
        corpus_id = patch.object(lc, "CORPUS_SHA256", self.corpus.digest)
        corpus_id.start()
        self.addCleanup(corpus_id.stop)
        self.render = lc.Renderer(self.corpus, Codec())

    def test_wrong_sibling(self):
        spec = dict(window=16384, family="edit", depth=52, boundary=8191)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)/"plan"
        path.write_text(json.dumps([dict(spec, id="a", seed=1), dict(spec, id="b", seed=2, turn=1)]))
        with self.assertRaisesRegex(ValueError, "matching original"):
            ls.read_plan(path)
        files = {"groups": io.StringIO()}
        with self.assertRaisesRegex(ValueError, "first difference"):
            ls.execute(ls.Wave(**spec, id="e", seed=1, turn=1), None, self.render, files, "test",
                       ls.RunState("m", 16384, 1, 0))
        self.assertEqual(json.loads(files["groups"].getvalue())["status"], "preparation_failed")

    def test_followups_and_ambiguous_plans(self):
        wave = dict(id="one", window=8192, depth=25, family="handoff", seed=42, shared=True, sessions=4)
        second = dict(wave, id="two", turn=1)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.json"
            for rows in ([second], [wave, dict(second, seed=7)], [wave, dict(second, sessions=2)],
                         [dict(wave, sessions=True)], [dict(wave, shared=1)], [wave, wave]):
                path.write_text(json.dumps(rows))
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    ls.read_plan(path)
            path.write_text('[{"id": "wave", "id": "wave"}]')
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                ls.read_plan(path)
            path.write_text(json.dumps([wave, second]))
            self.assertEqual([x.turn for x in ls.read_plan(path)], [0, 1])

    def test_edit_offsets_and_shared_messages(self):
        case = lc.Case("edit", 38, 52)
        original = self.render.prepare(case, 16384, boundary=8191)
        state = ls.RunState("m", 16384, 1, 0, original.tokens, original.meta["alignment_offset"] + 1)
        wave = ls.Wave(id="e", window=16384, seed=38, depth=52, family="edit", turn=1, boundary=8191)
        with self.assertRaisesRegex(ValueError, "source offset"):
            ls.execute(wave, None, self.render, {"groups": io.StringIO()}, "run", state)
        state.offset -= 1
        with patch.object(ls, "_before_wave", side_effect=ValueError("reached preflight")):
            with self.assertRaisesRegex(ValueError, "reached preflight"):
                ls.execute(wave, None, self.render, {"groups": io.StringIO()}, "run", state)

        wave = ls.Wave(id="h", window=16384, seed=12, depth=25, family="handoff", sessions=2, shared=True)
        items = [self.render.prepare(c, wave.window) for c in wave.cases()]
        items[1].messages[0]["content"] += "different"
        with patch.object(self.render, "prepare", side_effect=items):
            with self.assertRaisesRegex(ValueError, "shared agent"):
                ls.execute(wave, None, self.render, {"groups": io.StringIO()}, "run", state)

    def test_idle_snapshot_and_cancellation_drain(self):
        client = Mock()
        state = ls.RunState("m", 8192, 1, 9)
        for serving, count, reason in ((2, 9, "capacity"), (1, 10, "requests")):
            client.json.side_effect = [dict(ready=True, model="m", max_context=8192),
                                       dict(activity={"in_flight": 0}, concurrency={"serving": serving}),
                                       dict(totals={"requests": count})]
            with self.assertRaisesRegex(ValueError, reason):
                ls._before_wave(client, state)
        client.json.side_effect = [dict(activity={"in_flight": n}) for n in (1, 0)]
        with patch.object(ls.time, "sleep") as pause:
            ls._drain(client)
            pause.assert_called_once()
        with self.assertRaises(TimeoutError):
            ls._drain(client, timeout=0)

    def test_overlapping_expert_counters_arent_additive(self):
        before = {"totals": {"requests": 5}}
        after = {"totals": {"requests": 7}, "requests": [{"expert_upload_mib": 25}]*2}
        self.assertIsNone(ls._server_stats(before, after, 2)["expert_upload_mib"])
        self.assertEqual(ls._server_stats(before, after, 1)["history"], "contaminated")

    def test_disconnect_and_interference(self):
        wave = ls.Wave(id="c", window=8192, depth=50, seed=7, family="lookup",
                       sessions=2, cache="observe", cancel="decode")

        def stream(item, rid, barrier, cancel, delay):
            barrier.wait(timeout=3)
            row = dict(rid=rid, case_id=item.meta["case_id"], start_ns=0, end_ns=10, submitted=True)
            events = []
            data = event({"content": "a"}) * 3 + final(p=len(item.tokens)) + DONE
            try:
                http.consume(io.BytesIO(data), row, events, iter(range(1, 7)).__next__, cancel=cancel)
                row["status"] = http.validate(row, len(item.tokens), 512)
            except http.ProtocolError as exc:
                row["status"] = exc.status
            return row, events

        for count in (2, 3):
            client = Mock()
            client.stream.side_effect = stream
            client.json.side_effect = [dict(activity={"in_flight": 0}),
                                       dict(totals={"requests": count}, requests=[{}, {}])]
            files = {k: io.StringIO() for k in ("cases", "groups", "requests", "events")}
            state = ls.RunState("m", 8192, 2, 0)
            with patch.object(ls, "_before_wave", return_value={"totals": {"requests": 0}}):
                if count == 2:
                    ls.execute(wave, client, self.render, files, "run", state)
                else:
                    with self.assertRaisesRegex(RuntimeError, "history_contaminated"):
                        ls.execute(wave, client, self.render, files, "run", state)
            group = json.loads(files["groups"].getvalue())
            self.assertEqual(group["status"], "client_cancel" if count == 2 else "history_contaminated")
            self.assertGreaterEqual(group["drain_end_ns"], group["end_ns"])

    def test_run_report_and_negative_controls(self):
        class Fake(Codec):
            options = {}
            suffix = []
            count = 0

            def __init__(self, *_):
                pass

            def configure(self, engine):
                pass

            def json(self, endpoint):
                if endpoint == "/health":
                    return dict(ready=True, model="m", max_context=32768)
                if endpoint == "/v1/status":
                    return dict(activity={"in_flight": 0}, concurrency={"serving": 1})
                return dict(engine={}, totals={"requests": self.count}, requests=[{}, {}])

            def stream(self, case, rid, barrier, cancel=None, delay_ms=0):
                barrier.wait(timeout=3)
                with lock:
                    self.count += 1
                row, events = dict(rid=rid, status="ok", case_id=case.meta["case_id"], start_ns=0), []
                answer = case.meta["expected"]
                if "/leak/" in rid:
                    answer = dict(answer, receipt=self.previous_receipt)
                if "/first/" in rid:
                    self.previous_receipt = answer["receipt"]
                body = event({"content": lc.canonical(answer)})
                finish = "length" if "/cut/" in rid else "stop"
                http.consume(io.BytesIO(body + final(p=len(case.tokens), finish=finish) + DONE), row, events,
                             clock=iter((1, 2, 3)).__next__)
                row["status"] = http.validate(row, len(case.tokens), case.meta["reserve"])
                return dict(row, end_ns=10**9), events

        lock = threading.Lock()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "logs"
            fixtures(root / "corpus")
            spec = dict(window=8192, depth=50, seed=7, family="lookup")
            plan = [dict(spec, id="a"), dict(spec, id="b", cache="warm"),
                    dict(spec, id="c", window=65536), dict(spec, id="d", sessions=2),
                    dict(spec, id="cut", seed=9)]
            (root / "plan").write_text(json.dumps(plan))
            args = ["run", "--corpus", str(root/"corpus"), "--out", str(out), "--profile", "mock",
                    "--url", "http://localhost", "--no-probe", "--plan", str(root/"plan"), "--model", "m"]
            with patch.object(ls, "Client", Fake), patch("sys.stdout", new=io.StringIO()):
                ls.main(args)
                with self.assertRaises(FileExistsError):
                    ls.main(args)
            pair = dict(spec, family="handoff", shared=True, window=16384, depth=25)
            leak = root / "leak-run"
            leak_plan = root / "leak-plan"
            leak_plan.write_text(json.dumps([dict(pair, id="first"), dict(pair, id="leak", turn=1)]))
            leak_args = [str(leak) if a == str(out) else str(leak_plan) if a == str(root/"plan") else a
                         for a in args]
            with patch.object(ls, "Client", Fake), patch("sys.stdout", new=io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "foreign_canary"):
                    ls.main(leak_args)
            failed = report.summarize(leak)["groups"][-1]
            self.assertEqual(failed["status"], "foreign_canary")
            self.assertFalse(failed["valid"])
            summary = report.summarize(out)
            self.assertEqual([g["status"] for g in summary["groups"]],
                             ["complete", "cache_mismatch", "context_limit", "complete", "complete"])
            self.assertEqual(summary["groups"][3]["load"], "burst")
            health = json.loads((out / "manifest.json").read_bytes())["health"]
            self.assertIs(health["ready"], True)
            self.assertEqual(health["max_context"], 32768)
            self.assertFalse(summary["lookup_by_depth"][0]["sufficient"])
            attempted, blocked = summary["lookup_by_depth"]
            self.assertEqual((attempted["unique_seeds"], attempted["passed"], attempted["invalid_attempts"]),
                             (2, 1, 1))
            self.assertEqual((blocked["planned_seeds"], blocked["unique_seeds"], blocked["wilson95"]), (1, 0, None))
            self.assertFalse(summary["groups"][4]["valid"])
            self.assertEqual(summary["cells"][0]["acceptance"], 0.5)
            ls.main(["report", str(out), "--out", str(out/"summary.json")])
            self.assertEqual(json.loads((out/"summary.json").read_text())["status_counts"], {"ok": 4, "truncated": 1})
            for name, key, bad, error in (
                ("cases", "seed", 100, "case does not match plan"),
                ("requests", "visible_ns", 99, "visible content"),
                ("requests", "truncated", True, "inconsistent finish"),
                ("groups", "end_ns", 50, "group boundaries"),
                ("groups", "guard_events", 1, "invalid completed group"),
            ):
                with self.subTest(field=key):
                    target = out / (name + ".jsonl")
                    raw = target.read_text()
                    first, rest = raw.split("\n", 1)
                    target.write_text(json.dumps({**json.loads(first), key: bad}) + "\n" + rest)
                    with self.assertRaisesRegex(ValueError, error):
                        report.summarize(out)
                    target.write_text(raw)
            with (out/"requests.jsonl").open("a") as f:
                f.write((out/"requests.jsonl").read_text().splitlines()[0] + "\n")
            with self.assertRaisesRegex(ValueError, "duplicate rid"):
                report.summarize(out)


if __name__ == "__main__":
    unittest.main()
