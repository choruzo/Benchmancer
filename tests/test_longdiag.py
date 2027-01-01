"""LS-02 variants, frozen plan, outcome categories and matched analysis. Offline only."""
import json
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from benchmancer import longcases as lc
from benchmancer import longdiag as ld
from benchmancer.longserve import read_plan
from tests.test_longcases import Codec, fixtures

FROZEN = Path(__file__).resolve().parents[1] / "examples" / "ls02"
NEW = ("lookup_nostaging", "lookup_mirror", "absent_nostaging", "absent_unrelated", "absent_mirror")


def lines(case):
    return [b.strip().split("\n")[1] for _, _, b in sorted(lc.scenario(case, {})[1])]


class VariantTests(unittest.TestCase):
    def test_variants_rewrite_only_distractors(self):
        for family in NEW:
            for seed in (3, 201, 7654321):
                for depth in lc.DEPTHS:
                    with self.subTest(family=family, seed=seed, depth=depth):
                        case = lc.Case(family, seed, depth)
                        original = lc.replace(case, family=ld.base(family))
                        prefix, records, _, question, expected = lc.scenario(case, {})
                        bprefix, brecords, _, bquestion, bexpected = lc.scenario(original, {})
                        self.assertEqual((prefix, question, expected), (bprefix, bquestion, bexpected))
                        self.assertEqual(case.salt, original.salt)
                        self.assertNotEqual(case.key, original.key)
                        self.assertEqual(sorted(r for _, r, _ in records), sorted(r for _, r, _ in brecords))
                        ticket = prefix.split("\n")[0]
                        # A lookup target never changes. Only absent_unrelated renames the archive.
                        if family != "absent_unrelated":
                            self.assertEqual([b for p, _, b in records if p == depth],
                                             [b for p, _, b in brecords if p == depth])
                        text = "".join(b for _, _, b in records)
                        if family.endswith("_mirror"):
                            self.assertEqual(sorted(b for _, _, b in records), sorted(b for _, _, b in brecords))
                            self.assertEqual(sorted(100 - p if p != depth else p for p, _, _ in brecords),
                                             [p for p, _, _ in records])
                        else:
                            self.assertEqual([p for p, _, _ in records], [p for p, _, _ in brecords])
                            self.assertNotIn(f"registry / {ticket} / staging", text)
                            self.assertEqual(len(text), len("".join(b for _, _, b in brecords)))
                        if family == "absent_unrelated":
                            self.assertNotIn(ticket[2:], text)
                        if family.endswith("_nostaging"):
                            self.assertEqual(text.count(ticket), 2)

    def test_unrelated_identifier_shares_no_position_or_pair(self):
        for i in range(300):
            code = lc.sha(str(i))[:8].upper()
            other = lc.unrelated(code)
            self.assertEqual(len(other), 8)
            self.assertTrue(all(a != b for a, b in zip(code, other)))
            self.assertFalse({code[j:j+2] for j in range(7)} & {other[j:j+2] for j in range(7)})
        self.assertEqual(lc.unrelated("4FA68541"), lc.unrelated("4FA68541"))

    def test_mirror_flips_the_competitor_side_only_at_middle_depths(self):
        for depth, side in ((25, "before"), (50, "after"), (75, "after")):
            records = lc.scenario(lc.Case("lookup_mirror", 9, depth), {})[1]
            staging = next(p for p, _, b in records if "/ staging /" in b)
            self.assertEqual(staging > depth, side == "after")
        self.assertTrue(all(c["depth"] in (25, 50, 75) for c in ld.cells() if c["family"].endswith("_mirror")))

    def test_overlapping_variant_records_are_rejected(self):
        def crowded(case, facts):
            return "T-00000000\nsys", [(50, "1", "a"), (52, "2", "b / staging / c")], "", "q", {"key": "x"}

        with patch.object(lc, "scenario", crowded):
            with self.assertRaisesRegex(ValueError, "overlapping"):
                lc._variant(lc.Case("lookup_nostaging", 1, 50), {})

    def test_byte_renders_are_matched(self):
        with tempfile.TemporaryDirectory() as temp:
            corpus = fixtures(Path(temp) / "corpus")
            plan = Path(temp) / "plan.json"
            waves = [ld._wave("t", i, "eval", "t", f, 16384, d, 55)
                     for i, (f, d) in enumerate((f, d) for f in ld.LOOKUPS + ld.ABSENTS for d in (25, 50, 75))]
            plan.write_bytes(ld._plan_bytes(waves))
            result = ld.render(corpus, plan, Codec())
        self.assertEqual(result["pairs"], 7 * 3)
        self.assertEqual(result["max_abs_prompt_delta"], 0)
        self.assertEqual(result["max_target_anchor_delta"], 0)
        self.assertEqual(result["oracle_mismatches"], 0)
        for pair in result["details"]:
            if not pair["b"].endswith("_mirror"):
                self.assertTrue(pair["same_sources"])
                self.assertEqual(pair["anchor_delta_max"], 0)
        self.assertEqual(result["identical_sources"], 5 * 3)


class PlanTests(unittest.TestCase):
    def test_frozen_files_match_the_generator_and_modules(self):
        self.assertEqual(ld.check(FROZEN), [])
        record = json.loads((FROZEN / "ls02-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["modules"], {p.name: lc.sha(p.read_bytes())
                                             for p in sorted(Path(lc.__file__).parent.glob("long*.py"))})
        self.assertEqual(record["corpus_sha256"], lc.CORPUS_SHA256)
        for name in ("pilot", "eval"):
            path = FROZEN / f"ls02-{name}.json"
            self.assertEqual(record["plans"][name]["sha256"], lc.sha(path.read_bytes()))

    def test_check_reports_a_tampered_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "frozen"
            ld.write(out)
            self.assertEqual(ld.check(out), [])
            with self.assertRaises(FileExistsError):
                ld.write(out)
            path = out / "ls02-eval.json"
            path.write_bytes(path.read_bytes().replace(b'"depth":95', b'"depth":94', 1))
            self.assertIn("ls02-eval.json differs from the generator", ld.check(out))

    def test_evaluation_design(self):
        waves = [vars(w) for w in read_plan(FROZEN / "ls02-eval.json")]
        generated = ld.evaluation_plan()
        self.assertEqual([{k: w[k] for k in g} for w, g in zip(waves, generated, strict=True)], generated)
        self.assertEqual(len(ld.cells()), 109)
        by_cell = defaultdict(list)
        for w in waves:
            by_cell[w["family"], w["window"], w["depth"]].append(w["seed"])
            self.assertEqual((w["split"], w["cache"], w["sessions"], w["reserve"], w["lang"]),
                             ("eval", "cold", 1, 512, "en"))
            self.assertLessEqual(w["window"], 131072)
        self.assertEqual(len(by_cell), 109)
        self.assertTrue(all(len(s) == len(set(s)) == 10 for s in by_cell.values()))
        self.assertEqual(len({frozenset(s) for s in by_cell.values()}), 1)
        blocks = [w["block"] for w in waves]
        self.assertEqual(blocks, sorted(blocks, key=["primary", "extension"].index))
        last = {}
        for i, w in enumerate(waves):
            salt = ld._salt(w)
            if salt in last:
                self.assertGreater(i - last[salt], ld.SPACING)
            last[salt] = i
        self.assertNotEqual([w["id"] for w in waves], sorted(w["id"] for w in waves)[::-1])
        depth_counts = Counter(w["depth"] for w in waves)
        self.assertGreater(min(depth_counts[d] for d in (50, 75, 95)), max(depth_counts[d] for d in (5, 25)))

    def test_pilot_is_disjoint_and_probes_the_cache(self):
        pilot = [vars(w) for w in read_plan(FROZEN / "ls02-pilot.json")]
        evaluation = [vars(w) for w in read_plan(FROZEN / "ls02-eval.json")]
        self.assertEqual({w["split"] for w in pilot}, {"pilot"})
        self.assertFalse({w["seed"] for w in pilot} & {w["seed"] for w in evaluation})
        self.assertEqual([w["window"] for w in pilot], sorted(w["window"] for w in pilot))
        probes = [i for i, w in enumerate(pilot) if w["cache"] == "observe"]
        self.assertEqual(len(probes), 2)
        original = pilot[probes[0] - 1]
        self.assertEqual({k: v for k, v in original.items() if k not in ("id", "block", "cache")},
                         {k: v for k, v in pilot[probes[0]].items() if k not in ("id", "block", "cache")})

    def test_estimate_uses_sweep_medians(self):
        est = ld.estimate([ld._wave("x", 1, "eval", "b", "lookup", 131072, 75, 1)])
        self.assertEqual(est["seconds"], round(31.1 + 16 / 200 + 5 + 2))
        self.assertAlmostEqual(ld._ttft(65536), (65536 - 512) / 4300)
        record = json.loads((FROZEN / "ls02-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["plans"]["eval"]["requests"], 1090)
        self.assertEqual(record["plans"]["pilot"]["requests"], 38)

    def test_contrasts_select_planned_waves(self):
        waves = [vars(w) for w in read_plan(FROZEN / "ls02-eval.json")]
        for spec in ld.contrasts():
            with self.subTest(spec["name"]):
                for side in ("a", "b"):
                    self.assertTrue(any(ld._select(w, spec[side]) for w in waves))


def row(text, status="ok", **extra):
    return dict(dict(text=text, status=status, submitted=True, cache_expected=True, score={"f1": 1.0}), **extra)


class OutcomeTests(unittest.TestCase):
    def classify(self, family, text, depth=75, seed=11, **extra):
        case = lc.Case(family, seed, depth)
        expected = lc.scenario(case, {})[-1]
        return ld.classify(family, seed, depth, "en", "eval", expected,
                           None if text is None else row(text, **extra))

    def values(self, family, depth=75, seed=11):
        return {v: k for k, v in ld.roles(lc.Case(family, seed, depth)).items()}

    def test_categories(self):
        roles = self.values("lookup")
        staging = roles["staging"]
        self.assertEqual(self.classify("lookup", json.dumps({"key": roles["target"]}))["category"], "exact")
        fenced = "```json\n" + json.dumps({"key": roles["target"]}) + "\n```"
        self.assertEqual(self.classify("lookup", fenced)["category"], "format")
        result = self.classify("lookup", json.dumps({"key": staging}))
        self.assertEqual((result["category"], result["fields"]), ("distractor", {"key": "distractor:staging"}))
        self.assertEqual(self.classify("lookup", '{"key":"V1"}')["category"], "fabricated")
        self.assertEqual(self.classify("lookup", '{"key":"UNKNOWN"}')["category"], "false_abstention")
        self.assertEqual(self.classify("lookup", '{"value":"V1"}')["category"], "wrong_keys")
        self.assertEqual(self.classify("lookup", "The key is V1")["category"], "unparseable")
        self.assertEqual(self.classify("lookup", '{"key":"V1","key":"V2"}')["category"], "unparseable")
        self.assertEqual(self.classify("lookup", "", status="truncated")["category"], "truncated")
        self.assertEqual(self.classify("lookup", "", status="http_error")["category"], "invalid")
        self.assertEqual(self.classify("lookup", None)["category"], "unsent")
        self.assertEqual(self.classify("lookup", "", status="timeout", submitted=False)["category"], "unsent")
        self.assertEqual(self.classify("lookup", json.dumps({"key": roles["target"]}),
                                       cache_expected=False)["category"], "cache_mismatch")

    def test_abstention_and_renamed_records(self):
        self.assertEqual(self.classify("absent", '{"key":"UNKNOWN"}')["category"], "exact")
        self.assertEqual(self.classify("absent", '```\n{"key":"UNKNOWN"}\n```')["category"], "format")
        for family, role in (("absent", "staging"), ("absent_nostaging", "staging_renamed"),
                             ("absent_unrelated", "archive_renamed"), ("absent", "archive")):
            value = self.values(family)[role]
            result = self.classify(family, json.dumps({"key": value}))
            self.assertEqual(result["fields"], {"key": f"false_positive:{role}"})
        self.assertEqual(self.classify("absent", '{"key":"V0000001"}')["category"], "fabricated")

    def test_multi_fields(self):
        roles = self.values("multi4")
        expected = lc.scenario(lc.Case("multi4", 11, 75), {})[-1]
        answer = dict(expected, K1=roles["debug:K1"], K2=roles["release:K3"])
        result = self.classify("multi4", json.dumps(answer))
        self.assertEqual(result["category"], "distractor")
        self.assertEqual(result["fields"]["K1"], "distractor:debug:K1")
        self.assertEqual(result["fields"]["K2"], "distractor:release:K3")
        self.assertEqual(self.classify("multi4", json.dumps({k: int(v[1:]) for k, v in expected.items()}))["category"],
                         "fabricated")


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.renderer = lc.Renderer(fixtures(self.root / "corpus"), Codec())
        specs = [(f, w, 75, s) for s in (5, 6, 7) for f, w in
                 (("lookup", 8192), ("lookup", 16384), ("lookup_nostaging", 16384),
                  ("absent", 16384), ("absent_unrelated", 16384))]
        self.waves = [ld._wave("a", i, "eval", "t", *spec) for i, spec in enumerate(specs)]
        self.plan = self.root / "plan.json"
        self.plan.write_bytes(ld._plan_bytes(self.waves))
        self.frozen = [vars(w) for w in read_plan(self.plan)]

    def run_dir(self, name, waves, answer):
        path = self.root / name
        path.mkdir()
        cases, requests, groups = [], [], []
        for w in waves:
            case = lc.Case(w["family"], w["seed"], w["depth"])
            meta = self.renderer.prepare(case, w["window"]).meta
            cases.append(dict(meta, rid=f"{name}/{w['id']}/0", group=w["id"]))
            groups.append(dict(id=w["id"], status="complete"))
            text = answer(w, meta)
            if text is not None:
                requests.append(dict(rid=f"{name}/{w['id']}/0", group=w["id"], text=text, status="ok",
                                     submitted=True, cache_expected=True, score={"f1": 1.0}))
        (path / "manifest.json").write_text(json.dumps(dict(version=lc.VERSION, plan=waves)), encoding="utf-8")
        for file, rows in (("cases", cases), ("requests", requests), ("groups", groups)):
            (path / f"{file}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return path

    def test_contrasts_categories_and_resume(self):
        def first(w, meta):
            if w["seed"] == 7 and w["family"] == "absent":
                return None          # interrupted before this wave
            values = {v: k for k, v in ld.roles(lc.Case(w["family"], w["seed"], w["depth"])).items()}
            if w["family"] == "lookup" and w["window"] == 16384:
                return json.dumps({"key": values["staging"]})
            if w["family"] == "absent":
                return json.dumps({"key": values["staging"]})
            return json.dumps(meta["expected"])

        one = self.run_dir("run-01", self.frozen, first)
        remaining = ld.tail(self.plan, [one])
        self.assertEqual([w["id"] for w in remaining], [w["id"] for w in self.frozen
                                                          if w["seed"] == 7 and w["family"] == "absent"])
        two = self.run_dir("run-02", remaining + [self.frozen[0]], lambda w, m: '{"key":"UNKNOWN"}')
        result = ld.analyze(self.plan, [one, two], [
            dict(name="competitor", kind="paired", a=dict(family="lookup", window=16384, depth=75),
                 b=dict(family="lookup_nostaging", window=16384, depth=75)),
            dict(name="length", kind="paired", a=dict(family="lookup", window=8192, depth=75),
                 b=dict(family="lookup", window=16384, depth=75)),
            dict(name="abstain", kind="paired", a=dict(family="absent", window=16384, depth=75),
                 b=dict(family="absent_unrelated", window=16384, depth=75)),
            dict(name="unpaired", kind="unpaired", a=dict(family="absent", window=16384),
                 b=dict(family="absent_unrelated", window=16384))])
        self.assertEqual(result["repeats_ignored"], {self.frozen[0]["id"]: 1})
        contrasts = {c["name"]: c for c in result["contrasts"]}
        self.assertEqual((contrasts["competitor"]["strict"]["only_b"], contrasts["competitor"]["strict"]["pairs"]),
                         (3, 3))
        self.assertAlmostEqual(contrasts["competitor"]["strict"]["mcnemar_p"], 0.25)
        self.assertEqual(contrasts["length"]["strict"]["only_a"], 3)
        # The resumed seed-7 absent wave abstained correctly.
        self.assertEqual((contrasts["abstain"]["strict"]["only_b"], contrasts["abstain"]["strict"]["both_pass"]), (2, 1))
        self.assertEqual(contrasts["abstain"]["strict"]["missing"], 0)
        self.assertLess(contrasts["unpaired"]["strict"]["difference_ci95"][0], 1)
        cells = {(c["family"], c["window"]): c for c in result["cells"]}
        absent = cells["absent", 16384]
        self.assertEqual(absent["categories"], {"exact": 1, "false_positive": 2})
        self.assertEqual(absent["field_labels"], {"exact": 1, "false_positive:staging": 2})
        self.assertEqual(cells["lookup", 16384]["categories"], {"distractor": 3})
        self.assertEqual(cells["absent_unrelated", 16384]["exact"]["passed"], 3)
        self.assertEqual(result["parity"]["max_abs_prompt_delta"], 0)
        self.assertEqual(result["parity"]["oracle_mismatches"], 0)
        self.assertEqual(ld.tail(self.plan, [one, two]), [])
        self.assertEqual(len(ld.tail(self.plan, [], block="t")), len(self.frozen))
        self.assertEqual(ld.tail(self.plan, [], block="extension"), [])
        out = self.root / "rest.json"
        ld.main(["tail", "--plan", str(self.plan), str(one), "--out", str(out)])
        self.assertEqual([vars(w)["id"] for w in read_plan(out)], [w["id"] for w in remaining])

    def test_unplanned_wave_and_changed_key_are_rejected(self):
        bad = dict(self.frozen[0], depth=74)
        path = self.run_dir("run-x", [bad], lambda w, m: "{}")
        with self.assertRaisesRegex(ValueError, "not in the frozen plan"):
            ld.analyze(self.plan, [path])
        path = self.run_dir("run-y", self.frozen[:1], lambda w, m: "{}")
        rows = [json.loads(line) for line in (path / "cases.jsonl").read_text().splitlines()]
        rows[0]["expected"] = {"key": "V9"}
        (path / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "answer key differs"):
            ld.analyze(self.plan, [path])
        unsent = ld.analyze(self.plan, [])
        self.assertTrue(all(c["unsent"] == c["planned"] and c["exact"]["rate"] is None for c in unsent["cells"]))


if __name__ == "__main__":
    unittest.main()
