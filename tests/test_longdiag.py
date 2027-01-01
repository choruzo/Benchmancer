"""LS-02 variants, frozen plan, outcome categories, statistics and matched analysis. Offline only."""
import io
import json
import tempfile
import unittest
from collections import defaultdict
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from benchmancer import longcases as lc
from benchmancer import longdiag as ld
from benchmancer import longserve as ls
from benchmancer import ls02_analysis as la
from benchmancer.longserve import read_plan
from tests.test_longcases import Codec, fixtures

FROZEN = Path(__file__).resolve().parents[1] / "examples" / "ls02"
NEW = ("lookup_nostaging", "lookup_unrelated", "lookup_keyless", "lookup_before", "lookup_after", "lookup_alias",
       "lookup_aliasdef", "lookup_glossary", "lookup_lexical", "absent_nostaging", "absent_unrelated", "absent_keyless",
       "absent_before", "absent_after")
ES = [vars(w) for w in read_plan(Path(__file__).resolve().parents[1] / "examples" / "ls02" / "ls02-es.json")]


COMPLETE = dict(status="complete")


def cold(meta, rate=4300.0):
    """Timings of a request prefilled from scratch, like every request of the sweep."""
    n = meta["prompt_n"]
    return dict(timings=dict(cache_n=0, prompt_n=n, prompt_per_second=rate),
                usage=dict(prompt_tokens=n, prompt_tokens_details=dict(cached_tokens=0)),
                start_ns=1_000_000_000, first_ns=1_000_000_000 + int(n / rate * 1e9) + 1)


def depths_of(selector):
    value = selector["depth"]
    return value if isinstance(value, list) else [value]


def orientation_consistent(spec):
    """A paired contrast may pool depths only if the competitor keeps its side on each arm."""
    sides = {(ld.competitor_side(spec["a"]["family"], d), ld.competitor_side(spec["b"]["family"], d))
             for d in depths_of(spec["a"])}
    return len(sides) == 1


class VariantTests(unittest.TestCase):
    def test_variants_keep_task_oracle_and_salt(self):
        for family in NEW:
            for seed in (3, 201, 7654321):
                for depth in (25, 50, 75):
                    with self.subTest(family=family, seed=seed, depth=depth):
                        case = lc.Case(family, seed, depth)
                        original = lc.replace(case, family=ld.base(family))
                        prefix, records, _, question, expected = lc.scenario(case, {})
                        bprefix, brecords, _, bquestion, bexpected = lc.scenario(original, {})
                        defined = lc.ALIAS_DEFINITION["en"]
                        self.assertEqual(prefix.endswith(defined), family in ("lookup_aliasdef", "lookup_glossary"))
                        self.assertEqual((prefix.removesuffix(defined), question, expected),
                                         (bprefix, bquestion, bexpected))
                        self.assertEqual(case.salt, original.salt)
                        self.assertNotEqual(case.key, original.key)
                        self.assertEqual(sorted(r for _, r, _ in records), sorted(r for _, r, _ in brecords))
                        ticket = prefix.split("\n")[0]
                        text = "".join(b for _, _, b in records)
                        target = f"registry / {ticket} / production /"
                        if ld.base(family) == "lookup" and family not in ("lookup_alias", "lookup_aliasdef"):
                            self.assertEqual([b for _, _, b in records if target in b],
                                             [b for _, _, b in brecords if target in b])
                        if family in ("lookup_nostaging", "absent_nostaging", "lookup_unrelated", "absent_unrelated",
                                      "absent_keyless", "lookup_keyless"):
                            self.assertNotIn(f"registry / {ticket} / staging", text)
                            self.assertEqual([p for p, _, _ in records], [p for p, _, _ in brecords])
                        if family in ("lookup_unrelated", "lookup_keyless", "absent_unrelated", "absent_keyless"):
                            self.assertEqual(text.count(ticket[2:]), text.count(target))
                        if family == "lookup_keyless":
                            self.assertEqual(text.count("key="), 1)
                            self.assertEqual(text.count("no key recorded"), 2)
                        if family == "absent_keyless":
                            [anchor] = [b for p, _, b in records if p == depth]
                            self.assertNotIn("key=", anchor)
                            self.assertEqual(text.count("key="), 2)
                        if family.endswith(("_before", "_after")):
                            staging = next(p for p, _, b in records if f"{ticket} / staging" in b)
                            self.assertEqual(staging, depth + (20 if family.endswith("_after") else -20))
                            self.assertNotIn(f"{ticket}-B", text)
                        if family in ("lookup_alias", "lookup_aliasdef"):
                            self.assertIn(f"registry / {ticket} / live / key={expected['key']}", text)
                            self.assertNotIn(target, text)
                        if family == "lookup_glossary":
                            self.assertEqual(records, brecords)
                        if family == "lookup_lexical":
                            self.assertIn(f"registry / {ticket} / products /", text)
                            self.assertNotIn("/ staging /", text)

    def test_unrelated_identifier_shares_no_position_or_pair(self):
        for i in range(300):
            code = lc.sha(str(i))[:8].upper()
            other = lc.unrelated(code)
            self.assertEqual(len(other), 8)
            self.assertTrue(all(a != b for a, b in zip(code, other)))
            self.assertFalse({code[j:j+2] for j in range(7)} & {other[j:j+2] for j in range(7)})

    def test_competitor_side(self):
        # The v1 layout moves the exact-ticket competitor with the target (#30).
        self.assertEqual([ld.competitor_side("lookup", d) for d in lc.DEPTHS],
                         ["after", "after", "before", "before", "before"])
        for depth in ld.SIDED:
            self.assertEqual(ld.competitor_side("lookup_before", depth), "before")
            self.assertEqual(ld.competitor_side("absent_after", depth), "after")
        self.assertIsNone(ld.competitor_side("lookup_unrelated", 50))
        self.assertIsNone(ld.competitor_side("absent_keyless", 50))
        self.assertEqual(ld.competitor_side("lookup_lexical", 75), "before")

    def test_keyed_sides_detect_any_moving_key(self):
        # Renamed keys in lookup_unrelated still cross the target with the depth.
        self.assertEqual(ld.keyed_sides("lookup_unrelated", 25), ("after", "after"))
        self.assertEqual(ld.keyed_sides("lookup_unrelated", 75), ("before", "before"))
        self.assertEqual(ld.keyed_sides("lookup", 50), ("before", "after"))
        self.assertEqual({ld.keyed_sides("lookup_keyless", d) for d in lc.DEPTHS}, {()})
        self.assertEqual(ld.keyed_sides("absent_keyless", 50), ("before", "after"))
        for spec in ld.contrasts():
            if spec["tier"] == "primary" and spec["mechanism"] in ("position", "length"):
                for side in ("a", "b"):
                    self.assertEqual({ld.keyed_sides(spec[side]["family"], d) for d in depths_of(spec[side])}, {()},
                                     spec["name"])
                self.assertFalse(spec["keyed_sides_vary"])
        flagged = {c["name"]: c["keyed_sides_vary"] for c in ld.contrasts()}
        self.assertTrue(flagged["target_depth/lookup_unrelated/32k"])
        self.assertTrue(flagged["renamed_keys/lookup/32k"])

    def test_invalid_variants_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "no room"):
            lc.scenario(lc.Case("lookup_before", 1, 5), {})
        with self.assertRaisesRegex(ValueError, "no room"):
            lc.scenario(lc.Case("absent_after", 1, 95), {})
        with patch.object(lc, "FAMILIES", lc.FAMILIES + ("multi2_keyless",)):
            with self.assertRaisesRegex(ValueError, "keyless"):
                lc.scenario(lc.Case("multi2_keyless", 1, 50), {})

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
                     for i, (f, d) in enumerate((f, d) for f in ld.LOOKUPS + ld.ABSENTS for d in ld.SIDED)]
            plan.write_bytes(ld._plan_bytes(waves))
            result = la.render(corpus, plan, Codec())
        self.assertEqual(result["pairs"], (len(ld.LOOKUPS + ld.ABSENTS) - 2) * 3)
        self.assertEqual(result["outside_limits"], 0)
        self.assertEqual(result["max_target_anchor_delta"], 0)
        self.assertEqual(result["oracle_mismatches"], 0)
        same_length = {"lookup_distinct", "lookup_nostaging", "lookup_unrelated", "absent_distinct",
                       "absent_nostaging", "absent_unrelated"}
        for pair in result["details"]:
            if pair["b"] in same_length:
                self.assertTrue(pair["same_sources"])
                self.assertEqual((pair["anchor_delta_max"], pair["prompt_delta"]), (0, 0))

    def test_parity_limits(self):
        a = dict(window=32768, reserve=512, depth=75, prompt_n=32000, evidence=[dict(target=75, token=24000)])
        self.assertTrue(la.pair_parity(a, dict(a, prompt_n=32000 - 80))["within"])
        self.assertFalse(la.pair_parity(a, dict(a, prompt_n=32000 - 81))["within"])
        self.assertTrue(la.pair_parity(a, dict(a, evidence=[dict(target=75, token=24032)]))["within"])
        self.assertFalse(la.pair_parity(a, dict(a, evidence=[dict(target=75, token=24033)]))["within"])
        self.assertTrue(la.pair_parity(a, dict(a, window=8192, prompt_n=7600))["within"])


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.waves = [vars(w) for w in read_plan(FROZEN / "ls02-eval.json")]
        self.pilot = [vars(w) for w in read_plan(FROZEN / "ls02-pilot.json")]

    def test_frozen_files_match_the_generator_and_modules(self):
        self.assertEqual(ld.check(FROZEN), [])
        record = json.loads((FROZEN / "ls02-freeze.json").read_text(encoding="utf-8"))
        modules = {p.name: lc.sha(p.read_bytes()) for p in sorted(Path(lc.__file__).parent.glob("long*.py"))}
        self.assertEqual(record["modules"], modules)
        self.assertEqual(record["expected_run"]["modules"], modules)
        self.assertNotIn("ls02_analysis.py", modules)
        self.assertEqual(record["protocol"], "ls02-diagnostics-4")
        self.assertIn("not a statistical certification", record["statistical_claim"])
        self.assertIn("not frozen, not executed", record["certification"]["status"])
        self.assertEqual(record["cache_check"], ld.CACHE_CHECK)
        self.assertEqual(record["es_translated"]["translated"], ["system instructions", "question"])
        for name in ("pilot", "eval", "es"):
            self.assertEqual(record["plans"][name]["sha256"], lc.sha((FROZEN / f"ls02-{name}.json").read_bytes()))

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
        generated = ld.evaluation_plan()
        self.assertEqual([{k: w[k] for k in g} for w, g in zip(self.waves, generated, strict=True)], generated)
        self.assertEqual(len(ld.cells()), 138)
        by_cell, seeds = defaultdict(list), defaultdict(set)
        for w in self.waves:
            by_cell[w["block"], w["family"], w["window"], w["depth"]].append(w["seed"])
            seeds[w["block"]].add(w["seed"])
            self.assertEqual((w["split"], w["cache"], w["sessions"], w["reserve"], w["lang"]),
                             ("eval", "cold", 1, 512, "en"))
            self.assertLessEqual(w["window"], 131072)
        self.assertEqual(len(by_cell), 138)
        self.assertTrue(all(len(s) == len(set(s)) == 10 for s in by_cell.values()))
        self.assertFalse(seeds["core"] & seeds["length"])
        blocks = [w["block"] for w in self.waves]
        self.assertEqual(blocks, sorted(blocks, key=list(ld.BLOCKS).index))
        last = {}
        for i, w in enumerate(self.waves):
            salt = ld._salt(w)
            if salt in last:
                self.assertGreater(i - last[salt], ld.SPACING)
            last[salt] = i
        self.assertFalse(any(w["family"].endswith("_mirror") for w in self.waves))

    def test_contrasts_pair_within_one_block_with_consistent_sides(self):
        mechanisms = defaultdict(int)
        for spec in ld.contrasts():
            with self.subTest(spec["name"]):
                if spec["tier"] == "primary":
                    mechanisms[spec["mechanism"]] += 1
                waves = ES if spec["tier"] == "exploratory" else self.waves
                if spec["kind"] != "paired":
                    self.assertTrue(any(ld._select(w, spec["a"]) for w in waves))
                    continue
                found = ld.pairs(spec, waves)
                self.assertEqual(len(found), 10 * len(depths_of(spec["a"])))
                ids = {w["id"]: w for w in waves}
                self.assertTrue(all(ids[a]["block"] == ids[b]["block"] and ids[a]["seed"] == ids[b]["seed"]
                                    for a, b in found))
                self.assertTrue(orientation_consistent(spec))
                if spec["name"].startswith("language/"):
                    self.assertTrue(all((ids[a]["lang"], ids[b]["lang"]) == ("en", "es") and
                                        {k: v for k, v in ids[a].items() if k not in ("id", "lang")} ==
                                        {k: v for k, v in ids[b].items() if k not in ("id", "lang")} for a, b in found))
        self.assertEqual({c["mechanism"] for c in ld.contrasts() if c["name"].startswith("language/")},
                         {"abstention", "exact_id_wrong_env", "partial_identifier", "position", "length", "values"})
        self.assertFalse(any(c["tier"] != "exploratory" and c["a"].get("block") == ld.ES_BLOCK for c in ld.contrasts()))
        self.assertEqual(dict(mechanisms), dict.fromkeys(
            ("abstention", "exact_id_wrong_env", "partial_identifier", "position", "length", "values"), 1))
        primary = {c["name"] for c in ld.contrasts() if c["tier"] == "primary"}
        self.assertIn("partial_id_competitor/lookup/32k", primary)
        for spec in ld.contrasts():
            if spec["mechanism"] == "abstention" or ld.base(spec["a"]["family"]) == "absent":
                self.assertEqual(spec["metric"], "lenient", spec["name"])
            if spec.get("group", "").startswith("competitor_side"):
                self.assertEqual(len(depths_of(spec["a"])), 1)
        self.assertEqual({c["name"] for c in ld.contrasts() if c.get("reading") == "principal"},
                         {"competitor_side/lookup/32k-d50", "competitor_side/absent/32k-d50",
                          "competitor_side/lookup/128k-d50"})

    def test_orientation_check_rejects_pooled_mirror(self):
        sel = dict(block="core", window=32768, depth=[25, 50, 75])
        self.assertFalse(orientation_consistent(dict(a=dict(sel, family="lookup"), b=dict(sel, family="lookup_mirror"))))
        self.assertTrue(orientation_consistent(dict(a=dict(sel, family="lookup_before"),
                                                    b=dict(sel, family="lookup_after"))))

    def test_pilot_is_spaced_disjoint_and_ends_with_probes(self):
        evaluation = {w["seed"] for w in self.waves}
        self.assertEqual({w["split"] for w in self.pilot}, {"pilot"})
        self.assertFalse({w["seed"] for w in self.pilot} & evaluation)
        cold = [w for w in self.pilot if w["cache"] == "cold"]
        self.assertEqual(len(cold), 66)
        self.assertEqual([(w["cache"], w["block"]) for w in self.pilot[-2:]], [("observe", ld.CACHE_REUSE_BLOCK)] * 2)
        self.assertEqual({w["block"] for w in cold}, {"pilot"})
        last = {}
        for i, w in enumerate(cold):
            salt = ld._salt(w)
            if salt in last:
                self.assertGreater(i - last[salt], ld.PILOT_SPACING)
            last[salt] = i

        def same(a, b):
            return {k: v for k, v in a.items() if k not in ("id", "block", "cache")} == \
                {k: v for k, v in b.items() if k not in ("id", "block", "cache")}

        self.assertTrue(same(self.pilot[-2], cold[-1]))
        self.assertTrue(same(self.pilot[-1], cold[0]))

    def test_estimate_reproduces_the_sweep(self):
        sweep = [ld._wave("s", i, "eval", "b", family, window, 75, i)
                 for window in ld.WAVE_S for i, family in enumerate(["lookup"] * 15 + ["absent"] * 5 + ["multi4"] * 5)]
        self.assertAlmostEqual(ld.estimate(sweep)["hours"], 0.4166, delta=0.4166 * 0.03)
        record = json.loads((FROZEN / "ls02-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["plans"]["eval"]["requests"], 1380)
        self.assertEqual(record["plans"]["pilot"]["requests"], 68)
        self.assertEqual(record["plans"]["es"]["requests"], 560)

    def test_es_subset_is_paired_by_instance(self):
        self.assertEqual(ld.es_plan(), [{k: w[k] for k in g} for w, g in zip(ES, ld.es_plan(), strict=True)])
        chosen, twins = ld.seed_sets(), defaultdict(dict)
        for w in ES:
            self.assertEqual((w["block"], w["split"], w["cache"], w["sessions"]), (ld.ES_BLOCK, "eval", "cold", 1))
            twins[w["family"], w["window"], w["depth"], w["seed"]][w["lang"]] = w
        self.assertTrue(all(set(t) == {"en", "es"} for t in twins.values()))
        self.assertEqual(len(twins), 280)
        cells_seen = defaultdict(set)
        for (family, window, depth, seed), pair in twins.items():
            cells_seen[family, window, depth].add(seed)
            en = lc.scenario(lc.Case(family, seed, depth, "en", split="eval"), {})
            es = lc.scenario(lc.Case(family, seed, depth, "es", split="eval"), {})
            # Same oracle, records and positions; only the instructions and question differ.
            self.assertEqual((en[1], en[4]), (es[1], es[4]))
            self.assertEqual(en[0].split("\n")[0], es[0].split("\n")[0])
            self.assertNotEqual((en[0], en[3]), (es[0], es[3]))
        for mechanism, family, window, depths, source in ld.ES_CELLS:
            for depth in depths:
                self.assertEqual(sorted(cells_seen[family, window, depth]), chosen[source])
                self.assertTrue(any(w["block"] == source and w["family"] == family and w["window"] == window
                                    and w["depth"] == depth for w in self.waves))
        last = {}
        for i, w in enumerate(ES):
            salt = ld._salt(w)
            if salt in last:
                self.assertGreater(i - last[salt], ld.SPACING)
            last[salt] = i
        self.assertLess(ld.estimate(ES)["hours"], ld.estimate(self.waves)["hours"] / 2)

    def test_language_drift_is_measured(self):
        with tempfile.TemporaryDirectory() as temp:
            corpus = fixtures(Path(temp) / "corpus")
            plan = Path(temp) / "plan.json"
            waves = [ld._wave("t", i, "eval", "es", f, 16384, d, 55, lang=lang)
                     for i, (f, d, lang) in enumerate((f, d, lang) for f in ("lookup", "absent_keyless", "multi8")
                                                      for d in (25, 75) for lang in ("en", "es"))]
            plan.write_bytes(ld._plan_bytes(waves))
            metas = la._metas(corpus, plan, Codec())
            result = la.language_drift(metas)
        self.assertEqual((result["pairs"], result["oracle_mismatches"], result["outside_limits"], result["orphans"]),
                         (6, 0, 0, []))
        orphaned = la.language_drift(metas[:-1])
        self.assertEqual((orphaned["pairs"], [o["langs"] for o in orphaned["orphans"]]), (5, [["en"]]))
        with redirect_stderr(io.StringIO()), patch.object(la, "_metas", side_effect=AssertionError("must not render")):
            for url in ("http://127.0.0.1:8086", "http://localhost:18763"):
                with self.assertRaises(SystemExit):
                    la.main(["drift", "--corpus", "x", "--plan", "y", "--url", url, "--model", "m",
                             "--deny-url", "http://localhost:18763"])
        self.assertEqual(len(result["cells"]), 6)
        for cell in result["cells"]:
            self.assertLessEqual(cell["target_shift_abs_max"], 16)

    def test_collector_refuses_an_unapproved_plan(self):
        args = ["run", "--plan", str(FROZEN / "ls02-pilot.json"), "--corpus", "x", "--out", "y", "--url",
                "http://127.0.0.1:9", "--model", "m", "--profile", "p", "--approved-plan", "0" * 64]
        with patch.object(ls, "run", side_effect=AssertionError("must not start")), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                ls.main(args)
        good = lc.sha((FROZEN / "ls02-pilot.json").read_bytes())
        with patch.object(ls, "run") as started:
            ls.main(args[:-1] + [good])
            ls.main(args[:-2])
        self.assertEqual(started.call_count, 2)

    def test_collector_refuses_denied_endpoints(self):
        base = ["run", "--plan", str(FROZEN / "ls02-pilot.json"), "--corpus", "x", "--out", "y",
                "--model", "m", "--profile", "p", "--url"]
        with patch.object(ls, "run", side_effect=AssertionError("must not start")), redirect_stderr(io.StringIO()):
            for url in ("http://127.0.0.1:8086", "http://localhost:8086/", "http://[::1]:8086"):
                with self.assertRaises(SystemExit):
                    ls.main(base + [url])
            with self.assertRaises(SystemExit):
                ls.main(base + ["http://127.0.0.1:18763", "--deny-url", "http://127.0.0.1:18763/v1"])
        self.assertFalse(ls.denied("http://127.0.0.1:18763"))
        self.assertTrue(ls.denied("http://127.0.0.1:18763", ["http://127.0.0.1:18763"]))
        with patch.object(ls, "run") as started:
            ls.main(base + ["http://127.0.0.1:18763"])
        started.assert_called_once()


def row(text, status="ok", **extra):
    return dict(dict(text=text, status=status, submitted=True, cache_expected=True, score={"f1": 1.0}), **extra)


class OutcomeTests(unittest.TestCase):
    def classify(self, family, text, depth=75, seed=11, **extra):
        expected = lc.scenario(lc.Case(family, seed, depth), {})[-1]
        return la.classify(family, seed, depth, "en", "eval", expected, None if text is None else row(text, **extra))

    def values(self, family, depth=75, seed=11):
        return {v: k for k, v in la.roles(lc.Case(family, seed, depth)).items()}

    def test_categories(self):
        roles = self.values("lookup")
        self.assertEqual(self.classify("lookup", json.dumps({"key": roles["target"]}))["category"], "exact")
        fenced = "```json\n" + json.dumps({"key": roles["target"]}) + "\n```"
        self.assertEqual(self.classify("lookup", fenced)["category"], "format")
        result = self.classify("lookup", json.dumps({"key": roles["staging"]}))
        self.assertEqual((result["category"], result["fields"]), ("distractor", {"key": "distractor:staging"}))
        self.assertEqual(self.classify("lookup", '{"key":"V1"}')["category"], "fabricated")
        self.assertEqual(self.classify("lookup", '{"key":"UNKNOWN"}')["category"], "false_abstention")
        self.assertEqual(self.classify("lookup", json.dumps({"key": roles["target"][1:]}))["category"], "value_format")
        self.assertEqual(self.classify("lookup", '{"value":"V1"}')["category"], "wrong_keys")
        self.assertEqual(self.classify("lookup", "The key is V1")["category"], "unparseable")
        self.assertEqual(self.classify("lookup", '{"key":"V1","key":"V2"}')["category"], "unparseable")
        self.assertEqual(self.classify("lookup", "", status="truncated")["category"], "truncated")
        self.assertEqual(self.classify("lookup", "", status="http_error")["category"], "invalid")
        self.assertEqual(self.classify("lookup", None)["category"], "unsent")
        self.assertEqual(self.classify("lookup", "", status="timeout", submitted=False)["category"], "unsent")
        self.assertEqual(self.classify("lookup", json.dumps({"key": roles["target"]}),
                                       cache_expected=False)["category"], "cache_mismatch")
        lexical = self.values("lookup_lexical")
        self.assertEqual(self.classify("lookup_lexical", json.dumps({"key": lexical["lexical"]}))["fields"],
                         {"key": "distractor:lexical"})
        alias = self.values("lookup_alias")
        self.assertEqual(self.classify("lookup_alias", json.dumps({"key": alias["target"]}))["category"], "exact")

    def test_alias_counts_only_where_defined(self):
        for family in ("lookup_alias", "lookup_aliasdef", "lookup_glossary"):
            values = self.values(family)
            self.assertEqual(self.classify(family, json.dumps({"key": values["target"]}))["category"], "exact")
            self.assertEqual(self.classify(family, json.dumps({"key": values["staging"]}))["category"], "distractor")
        # Undefined alias: UNKNOWN follows a convention and is not scored.
        for text in ('{"key":"UNKNOWN"}', '{"key":"N/A"}', '{"key":""}', '{"key":null}', '{"key":" none "}',
                     '{"key":"not found"}'):
            result = self.classify("lookup_alias", text)
            self.assertEqual((result["category"], result["fields"]), ("alias_convention", {"key": "alias_convention"}),
                             text)
            self.assertEqual(self.classify("lookup_aliasdef", text)["category"],
                             "false_abstention" if "UNKNOWN" in text else "fabricated", text)
        self.assertEqual(self.classify("lookup_alias", '{"key":"V1"}')["category"], "fabricated")
        self.assertEqual(self.classify("lookup_aliasdef", '{"key":"UNKNOWN"}')["category"], "false_abstention")
        self.assertEqual(self.classify("lookup_glossary", '{"key":"UNKNOWN"}')["category"], "false_abstention")
        self.assertTrue(la.alias_defined(lc.Case("lookup_aliasdef", 1, 75, "es")))
        self.assertFalse(la.alias_defined(lc.Case("lookup_alias", 1, 75)))
        wave = ld._wave("x", 1, "eval", "core", "lookup_alias", 32768, 75, 11)
        meta = dict(prompt_n=32000, expected=lc.scenario(lc.Case("lookup_alias", 11, 75, split="eval"), {})[-1])
        outcome = la._outcome(wave, dict(case=meta, group=COMPLETE, request=row('{"key":"UNKNOWN"}', **cold(meta))))
        summary = la.summarize_cell([outcome])
        self.assertEqual((summary["alias_convention"], summary["sent"], summary["submitted"], summary["content"]["rate"]),
                         (1, 1, 0, None))
        self.assertNotIn("false_abstention", summary["field_labels"])
        semantic = next(c for c in ld.contrasts() if c["name"] == "semantic_alias/lookup/32k")
        self.assertEqual((semantic["a"]["family"], semantic["b"]["family"]), ("lookup_glossary", "lookup_aliasdef"))
        self.assertFalse(any("lookup_alias" in (c["a"]["family"], (c["b"] or {}).get("family")) for c in ld.contrasts()))

    def test_cache_evidence(self):
        wave = ld._wave("x", 1, "eval", "core", "lookup", 32768, 75, 11)
        meta = dict(prompt_n=32000)
        attempt = lambda **kw: dict(case=meta, request=row("{}", **dict(cold(meta), **kw)))
        self.assertEqual(la.cache_evidence(wave, attempt()), [])
        self.assertIsNone(la.cache_evidence(dict(wave, cache="observe"), attempt()))
        self.assertIsNone(la.cache_evidence(wave, None))
        good = cold(meta)
        for change, reason in ((dict(timings=dict(good["timings"], cache_n=512)), "cache_n"),
                               (dict(timings=dict(good["timings"], cache_n=None)), "cache_n"),
                               (dict(usage=dict(good["usage"], prompt_tokens_details=dict(cached_tokens=9))), "cached_tokens"),
                               (dict(timings=dict(good["timings"], prompt_n=24000)), "prompt_n"),
                               (dict(timings=dict(good["timings"], prompt_per_second=9000.0)), "prefill_rate"),
                               (dict(first_ns=good["start_ns"] + 10**9), "ttft")):
            with self.subTest(reason):
                self.assertIn(reason, la.cache_evidence(wave, attempt(**change)))
        key = lc.scenario(lc.Case("lookup", 11, 75, split="eval"), {})[-1]
        failed = la._outcome(wave, dict(case=dict(meta, expected=key), group=COMPLETE,
                                         request=row(json.dumps(key), **dict(good, timings=dict(good["timings"], cache_n=7)))))
        self.assertEqual((failed["category"], failed["cache_reasons"]), ("cache_mismatch", ["cache_n"]))

    def test_abstention_labels(self):
        self.assertEqual(self.classify("absent", '{"key":"UNKNOWN"}')["category"], "exact")
        self.assertEqual(self.classify("absent", '{"key":"unknown"}')["category"], "value_format")
        wave = ld._wave("x", 1, "eval", "core", "absent_keyless", 32768, 75, 11)
        meta = dict(prompt_n=32000, expected={"key": "UNKNOWN"})
        lowered = la._outcome(wave, dict(case=meta, group=COMPLETE, request=row('{"key":"unknown"}', **cold(meta))))
        self.assertEqual((lowered["lenient"], lowered["content"], lowered["strict"]), (True, False, False))
        self.assertEqual(self.classify("absent", '```\n{"key":"UNKNOWN"}\n```')["category"], "format")
        for family, role in (("absent", "staging"), ("absent", "archive"), ("absent", "B"),
                             ("absent_nostaging", "staging_renamed"), ("absent_unrelated", "archive_renamed"),
                             ("absent_keyless", "B_renamed"), ("absent_keyless", "staging_renamed")):
            value = self.values(family)[role]
            result = self.classify(family, json.dumps({"key": value}))
            self.assertEqual((result["category"], result["fields"]), ("false_positive", {"key": f"false_positive:{role}"}))
        self.assertNotIn("archive_renamed", self.values("absent_keyless"))
        self.assertEqual(self.classify("absent", '{"key":"V0000001"}')["category"], "fabricated")

    def test_multi_fields_and_prefix_dropped(self):
        roles = self.values("multi4")
        expected = lc.scenario(lc.Case("multi4", 11, 75), {})[-1]
        result = self.classify("multi4", json.dumps(dict(expected, K1=roles["debug:K1"], K2=roles["release:K3"])))
        self.assertEqual(result["category"], "distractor")
        self.assertEqual(result["fields"]["K1"], "distractor:debug:K1")
        self.assertEqual(result["fields"]["K2"], "distractor:release:K3")
        self.assertEqual(result["positions"]["K0"], 75)
        self.assertEqual(len(set(result["positions"].values())), 4)
        # Like w056-multi4-64k-d75-s301 in the sweep: every value without its V prefix.
        dropped = self.classify("multi4", json.dumps({k: v[1:] for k, v in expected.items()}))
        self.assertEqual((dropped["category"], set(dropped["fields"].values())), ("value_format", {"value_format"}))
        numbers = self.classify("multi4", json.dumps({k: int(v[1:]) for k, v in expected.items()}))
        self.assertEqual(numbers["category"], "value_format")

    def test_join_calculation(self):
        case = lc.Case("join", 11, 75)
        expected = lc.scenario(case, {})[-1]
        reserved, total, other = la._join_numbers(case)
        self.assertEqual(expected["free"], str(total - reserved))
        for value, label in ((total, "total_only"), (reserved, "reserved_only"), (other - reserved, "other_cluster"),
                             (total + reserved, "added"), (total - reserved + 1, "arithmetic")):
            result = self.classify("join", json.dumps(dict(expected, free=str(value))))
            self.assertEqual((result["category"], result["fields"]["free"]), ("calculation", "calculation:" + label))
        self.assertEqual(self.classify("join", json.dumps(dict(expected, free=int(expected["free"]))))["category"],
                         "format")
        wrong = next(v for v, r in la.roles(case).items() if r == "inventory_other")
        self.assertEqual(self.classify("join", json.dumps(dict(expected, cluster=wrong)))["fields"]["cluster"],
                         "distractor:inventory_other")


class StatisticsTests(unittest.TestCase):
    def test_adjustments(self):
        self.assertEqual([round(p, 6) for p in la.holm([0.01, 0.04, 0.03])], [0.03, 0.06, 0.06])
        self.assertEqual([round(p, 6) for p in la.benjamini_hochberg([0.01, 0.04, 0.03])], [0.03, 0.04, 0.04])
        self.assertEqual(la.holm([None, 0.02]), [None, 0.04])
        self.assertEqual([None if p is None else round(p, 6) for p in la.benjamini_hochberg([None, 0.02])],
                         [None, 0.04])

    def test_exact_tests(self):
        self.assertAlmostEqual(la.fisher(8, 10, 2, 10), 0.02301, places=4)
        self.assertEqual(la.fisher(5, 10, 5, 10), 1.0)
        self.assertAlmostEqual(la.binomial_less(5, 10, 0.8), 0.032793, places=5)
        self.assertIsNone(la.fisher(0, 0, 1, 2))

    def test_paired_interval(self):
        ci = la.newcombe_paired(10, 1, 8, 11)
        self.assertLess(ci[0], 7 / 30)
        self.assertGreater(ci[1], 7 / 30)
        self.assertGreater(ci[0], 0)
        low, high = la.newcombe_paired(10, 8, 1, 11)
        self.assertAlmostEqual(low, -ci[1])
        self.assertAlmostEqual(high, -ci[0])
        same = la.newcombe_paired(15, 0, 0, 15)
        self.assertTrue(same[0] < 0 < same[1])
        self.assertIsNone(la.newcombe_paired(0, 0, 0, 0))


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
        self.expected = dict(ld.EXPECTED_RUN, modules={"longcases.py": "x"})
        self.contrasts = [
            dict(name="competitor", tier="primary", kind="paired", metric="content", group="g",
                 a=dict(family="lookup", window=16384, depth=75), b=dict(family="lookup_nostaging", window=16384, depth=75)),
            dict(name="length", tier="secondary", kind="paired", metric="content",
                 a=dict(family="lookup", window=8192, depth=75), b=dict(family="lookup", window=16384, depth=75)),
            dict(name="abstain", tier="secondary", kind="paired", metric="strict", group="g",
                 a=dict(family="absent", window=16384, depth=75), b=dict(family="absent_unrelated", window=16384, depth=75)),
            dict(name="unpaired", tier="secondary", kind="unpaired", metric="content",
                 a=dict(family="absent", window=16384), b=dict(family="absent_unrelated", window=16384)),
            dict(name="binomial", tier="primary", kind="binomial", metric="content", p0=0.8, alternative="less",
                 a=dict(family="absent_unrelated", window=16384))]
        self.freeze = self.root / "freeze.json"
        self.freeze.write_text(json.dumps(dict(protocol="test", plans={"x": {"sha256": lc.sha(self.plan.read_bytes())}},
                                               parity=ld.PARITY, expected_run=self.expected,
                                               contrasts=self.contrasts)), encoding="utf-8")

    def run_dir(self, name, waves, answer, manifest=None, instance=None, group_status=None):
        path = self.root / name
        path.mkdir()
        cases, requests, groups = [], [], []
        for w in waves:
            meta = self.renderer.prepare(lc.Case(w["family"], w["seed"], w["depth"]), w["window"]).meta
            cases.append(dict(meta, rid=f"{name}/{w['id']}/0", group=w["id"]))
            status = (group_status or {}).get(w["id"], "complete")
            if status is not None:
                groups.append(dict(id=w["id"], status=status))
            text = answer(w, meta)
            if text is not None:
                requests.append(dict(rid=f"{name}/{w['id']}/0", group=w["id"], text=text, status="ok",
                                     submitted=True, cache_expected=True, score={"f1": 1.0}, **cold(meta)))
        e = self.expected
        base_manifest = dict(version=lc.VERSION, plan=waves, corpus_sha256=e["corpus_sha256"], modules=e["modules"],
                             request=e["request"], health=dict(e["health"], ready=True), engine=dict(e["engine"]),
                             sensors=dict(e["sensors"]), profile="p", rendered_suffix_ids=None, serving=4)
        (path / "manifest.json").write_text(json.dumps(dict(base_manifest, **(manifest or {}))), encoding="utf-8")
        (path / la.INSTANCE_FILE).write_text(json.dumps(instance or dict(
            weights_sha256="w" * 64, quantization="IQ3_XXS", tokenizer_sha256="t", chat_template_sha256="c")))
        for file, rows in (("cases", cases), ("requests", requests), ("groups", groups)):
            (path / f"{file}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return path

    def test_contrasts_categories_and_resume(self):
        def first(w, meta):
            if w["seed"] == 7 and w["family"] == "absent":
                return None          # interrupted before this wave
            values = {v: k for k, v in la.roles(lc.Case(w["family"], w["seed"], w["depth"])).items()}
            if w["family"] in ("absent", "lookup") and w["window"] == 16384:
                return json.dumps({"key": values["staging"]})
            return json.dumps(meta["expected"])

        one = self.run_dir("run-01", self.frozen, first)
        remaining = la.tail(self.plan, [one])
        self.assertEqual([w["id"] for w in remaining],
                         [w["id"] for w in self.frozen if w["seed"] == 7 and w["family"] == "absent"])
        two = self.run_dir("run-02", remaining + [self.frozen[0]], lambda w, m: '{"key":"UNKNOWN"}')
        result = la.analyze(self.plan, [one, two], freeze=self.freeze)
        self.assertEqual(result["repeats_ignored"], {self.frozen[0]["id"]: 1})
        self.assertEqual(result["analysis_version"], la.ANALYSIS_VERSION)
        contrasts = {c["name"]: c for c in result["contrasts"]}
        competitor = contrasts["competitor"]["content"]
        self.assertEqual((competitor["only_b"], competitor["pairs"], competitor["excluded_parity"]), (3, 3, 0))
        self.assertAlmostEqual(competitor["p"], 0.25)
        self.assertGreater(competitor["difference_ci95"][0], 0)
        self.assertEqual(contrasts["competitor"]["adjustment"], "holm")
        self.assertEqual(contrasts["length"]["content"]["only_a"], 3)
        self.assertEqual(contrasts["length"]["adjustment"], "benjamini-hochberg")
        abstain = contrasts["abstain"]["strict"]
        self.assertEqual((abstain["only_b"], abstain["both_pass"]), (2, 1))
        self.assertAlmostEqual(contrasts["binomial"]["content"]["p"], 1.0)
        self.assertIsNotNone(contrasts["unpaired"]["content"]["difference_ci95"])
        cells = {(c["family"], c["window"]): c for c in result["cells"]}
        self.assertEqual(cells["absent", 16384]["categories"], {"exact": 1, "false_positive": 2})
        self.assertEqual(cells["absent", 16384]["field_labels"], {"exact": 1, "false_positive:staging": 2})
        self.assertEqual(cells["lookup", 16384]["categories"], {"distractor": 3})
        self.assertEqual(result["parity"]["outside_limits"], 0)
        self.assertEqual([m["name"] for m in result["heterogeneity"]["g"]["members"]], ["competitor", "abstain"])
        self.assertEqual(la.tail(self.plan, [one, two]), [])
        self.assertEqual(len(la.tail(self.plan, [], block="t")), len(self.frozen))
        out = self.root / "rest.json"
        with redirect_stderr(io.StringIO()), patch("sys.stdout", io.StringIO()):
            ld.main(["tail", "--plan", str(self.plan), str(one), "--out", str(out)])
        self.assertEqual([vars(w)["id"] for w in read_plan(out)], [w["id"] for w in remaining])
        # The first draft's import path keeps working.
        self.assertIs(ld.analyze, la.analyze)
        self.assertIs(ld.classify, la.classify)

    def test_run_identity_is_checked(self):
        def answer(w, m):
            return "{}"

        cases = [("power", dict(manifest=dict(sensors=dict(power_cap_uw=300000000))), "sensors.power_cap_uw"),
                 ("effort", dict(manifest=dict(request=dict(self.expected["request"], reasoning_effort="low"))),
                  "request.reasoning_effort"),
                 ("modules", dict(manifest=dict(modules={"longcases.py": "y"})), "mismatched modules"),
                 ("ctx", dict(manifest=dict(health=dict(self.expected["health"], max_context=131072))),
                  "health.max_context"),
                 ("quant", dict(instance=dict(weights_sha256="w", quantization="Q4", tokenizer_sha256="t",
                                              chat_template_sha256="c")), "instance.quantization"),
                 ("blank", dict(instance=dict(weights_sha256="", quantization="IQ3_XXS", tokenizer_sha256="t",
                                              chat_template_sha256="c")), "lacks weights_sha256")]
        for name, kwargs, message in cases:
            with self.subTest(name):
                path = self.run_dir("run-" + name, self.frozen[:1], answer, **kwargs)
                with self.assertRaisesRegex(ValueError, message):
                    la.analyze(self.plan, [path], freeze=self.freeze)
        missing = self.run_dir("run-missing", self.frozen[:1], answer)
        (missing / la.INSTANCE_FILE).unlink()
        with self.assertRaisesRegex(ValueError, "missing ls02-instance"):
            la.analyze(self.plan, [missing], freeze=self.freeze)
        first = self.run_dir("run-a", self.frozen[:1], answer)
        other = self.run_dir("run-b", self.frozen[1:2], answer, instance=dict(
            weights_sha256="v" * 64, quantization="IQ3_XXS", tokenizer_sha256="t", chat_template_sha256="c"))
        with self.assertRaisesRegex(ValueError, "differs from the first run in instance"):
            la.analyze(self.plan, [first, other], freeze=self.freeze)
        profile = self.run_dir("run-c", self.frozen[1:2], answer, manifest=dict(profile="other"))
        with self.assertRaisesRegex(ValueError, "profile"):
            la.analyze(self.plan, [first, profile], freeze=self.freeze)
        self.assertEqual(len(la.analyze(self.plan, [first], freeze=self.freeze)["runs"]), 1)
        stranger = self.root / "other-plan.json"
        stranger.write_bytes(ld._plan_bytes(self.waves[:2]))
        with self.assertRaisesRegex(ValueError, "not part of this freeze"):
            la.analyze(stranger, [], freeze=self.freeze)

    def test_unplanned_wave_and_changed_key_are_rejected(self):
        path = self.run_dir("run-x", [dict(self.frozen[0], depth=74)], lambda w, m: "{}")
        with self.assertRaisesRegex(ValueError, "not in the frozen plan"):
            la.analyze(self.plan, [path])
        path = self.run_dir("run-y", self.frozen[:1], lambda w, m: "{}")
        rows = [json.loads(line) for line in (path / "cases.jsonl").read_text().splitlines()]
        rows[0]["expected"] = {"key": "V9"}
        (path / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "answer key differs"):
            la.analyze(self.plan, [path])
        unsent = la.analyze(self.plan, [])
        self.assertTrue(all(c["unsent"] == c["planned"] and c["exact"]["rate"] is None for c in unsent["cells"]))

    def test_cache_gate_reuse_probes_and_language_tier(self):
        waves = [ld._wave("g", i, "eval", "es", "lookup", 16384, 75, seed, lang=lang)
                 for i, (seed, lang) in enumerate((s, l) for s in (5, 6, 7) for l in ("en", "es"))]
        waves.append(dict(waves[0], id="g9999-probe", block=ld.CACHE_REUSE_BLOCK, cache="observe"))
        plan = self.root / "gate.json"
        plan.write_bytes(ld._plan_bytes(waves))
        frozen = [vars(w) for w in read_plan(plan)]

        def answer(w, meta):
            return json.dumps(meta["expected"] if w["lang"] == "en" else {"key": "UNKNOWN"})

        path = self.run_dir("run-gate", frozen, answer)
        self.assertTrue(la.cache_gate(plan, [path])["passed"])
        self.assertEqual(la.cache_gate(plan, [path])["cold_checked"], 6)
        # An incomplete pilot fails: every planned cold wave must be submitted.
        partial = self.run_dir("run-partial", frozen[:1], answer)
        gate = la.cache_gate(plan, [partial])
        self.assertEqual((gate["cold_planned"], gate["cold_checked"], gate["passed"]), (6, 1, False))
        self.assertEqual(sorted(f["reasons"] for f in gate["failures"]), [["unsent"]] * 5)
        self.assertEqual(la.cache_gate(plan, [partial], block="other")["passed"], False)
        rows = [json.loads(line) for line in (path / "requests.jsonl").read_text().splitlines()]
        rows[-1]["timings"]["cache_n"] = 4096          # the probe may reuse: reported, not a failure
        rows[0]["timings"]["cache_n"] = 4096           # a cold quality wave may not
        (path / "requests.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        gate = la.cache_gate(plan, [path])
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["failures"], [dict(id=frozen[0]["id"], reasons=["cache_n"])])
        self.assertEqual([p["cache_n"] for p in gate["probes"]], [4096])
        with redirect_stderr(io.StringIO()), patch("sys.stdout", io.StringIO()), self.assertRaises(SystemExit):
            la.main(["cache-gate", "--plan", str(plan), str(path)])
        spec = dict(name="language", tier="exploratory", kind="paired", metric="content",
                    a=dict(block="es", family="lookup", lang="en"), b=dict(block="es", family="lookup", lang="es"))
        result = la.analyze(plan, [path], [spec])
        self.assertEqual({c["block"] for c in result["cells"]}, {"es"})
        cells = {c["lang"]: c for c in result["cells"]}
        self.assertEqual((cells["en"]["planned"], cells["es"]["planned"]), (3, 3))
        # EN: one cold wave lacks cold-cache evidence; it is not scored and flags the cell.
        self.assertEqual((cells["en"]["submitted"], cells["en"]["content"]["rate"]), (2, 1.0))
        self.assertTrue(cells["en"]["cache_flag"])
        self.assertEqual(cells["es"]["categories"], {"false_abstention": 3})
        self.assertEqual(cells["es"]["content"]["rate"], 0.0)
        self.assertFalse(cells["es"]["cache_flag"])
        self.assertEqual({c["lang"] for c in result["pooled_over_depth"]}, {"en", "es"})
        self.assertEqual(result["cache"]["flagged_cells"],
                         [dict(block="es", lang="en", family="lookup", window=16384, depth=75)])
        self.assertTrue(result["contrasts"][0]["cache_flag"])
        self.assertEqual(result["statistical_claim"], la.NO_FREEZE_CLAIM)
        self.assertNotIn("language", result["heterogeneity"])
        self.assertEqual([p["id"] for p in result["cache"]["reuse_probes"]], ["g9999-probe"])
        self.assertEqual(result["cache"]["cold_failures"], [(frozen[0]["id"], ["cache_n"])])
        language = result["contrasts"][0]
        self.assertEqual(language["adjustment"], "benjamini-hochberg")
        self.assertEqual((language["content"]["pairs"], language["content"]["only_a"], language["content"]["missing"]),
                         (2, 2, 0))

    def test_invalid_groups_fail_and_are_reported(self):
        # Every answer is correct, but the collector did not close some groups cleanly.
        lookups = [w for w in self.frozen if w["family"] in ("lookup", "lookup_nostaging") and w["window"] == 16384]
        bad = {lookups[0]["id"]: "history_contaminated", lookups[1]["id"]: "guard", lookups[2]["id"]: None}
        path = self.run_dir("run-g", self.frozen, lambda w, m: json.dumps(m["expected"]), group_status=bad)
        result = la.analyze(self.plan, [path], freeze=self.freeze)
        outcomes = {c["family"]: c for c in result["cells"] if c["window"] == 16384}
        self.assertEqual(sum(c["group_invalid"] for c in outcomes.values()), 3)
        for family in ("lookup", "lookup_nostaging"):
            cell = outcomes[family]
            self.assertEqual(cell["submitted"], 3)      # retained in the denominator
            self.assertEqual(cell["content"]["passed"], 3 - cell["group_invalid"])
            self.assertEqual(cell["group_flag"], cell["group_invalid"] > 0)
        contrast = {c["name"]: c for c in result["contrasts"]}["competitor"]
        arms = contrast["group_invalid"]
        self.assertEqual(arms["a"]["group_invalid"] + arms["b"]["group_invalid"], 3)
        self.assertTrue(contrast["group_flag"])
        paired = contrast["content"]
        self.assertEqual(paired["pairs"], 3)
        self.assertEqual((paired["group_invalid_a"], paired["group_invalid_b"]),
                         (arms["a"]["group_invalid"], arms["b"]["group_invalid"]))
        self.assertEqual(paired["both_pass"] + paired["only_a"] + paired["only_b"] + paired["both_fail"], 3)
        self.assertEqual(len(result["cache"]["group_flagged_cells"]), 2)
        gate = la.cache_gate(self.plan, [path])
        self.assertFalse(gate["passed"])
        self.assertEqual(sorted(r for f in gate["failures"] for r in f["reasons"]),
                         ["group:guard", "group:history_contaminated", "group:missing"])
        outcome = la._outcome(self.frozen[0], dict(case=None, group=dict(status="history_unavailable"),
                                                   request=row(json.dumps(lc.scenario(lc.Case(
                                                       self.frozen[0]["family"], self.frozen[0]["seed"],
                                                       self.frozen[0]["depth"], split="eval"), {})[-1]))))
        self.assertEqual(outcome["category"], "cache_mismatch")   # no timings: cache evidence comes first
        meta = dict(prompt_n=32000, expected={"key": "UNKNOWN"})
        wave = ld._wave("x", 1, "eval", "core", "absent_keyless", 32768, 75, 11)
        invalid = la._outcome(wave, dict(case=meta, group=dict(status="history_unavailable"),
                                         request=row('{"key":"UNKNOWN"}', **cold(meta))))
        self.assertEqual((invalid["category"], invalid["answer_category"], invalid["group_status"], invalid["lenient"]),
                         ("group_invalid", "exact", "history_unavailable", False))

    def test_parity_exclusion_and_sensitivity(self):
        def shifted(meta):
            meta = json.loads(json.dumps(meta))
            meta["prompt_n"] -= 200
            return meta

        path = self.run_dir("run-z", self.frozen, lambda w, m: json.dumps(m["expected"]))
        rows = [json.loads(line) for line in (path / "cases.jsonl").read_text().splitlines()]
        rows = [shifted(r) if r["family"] == "lookup_nostaging" else r for r in rows]
        (path / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        metas = {r["group"]: r for r in rows}
        requests = [dict(r, **cold(metas[r["group"]])) for r in
                    map(json.loads, (path / "requests.jsonl").read_text().splitlines())]
        (path / "requests.jsonl").write_text("".join(json.dumps(r) + "\n" for r in requests), encoding="utf-8")
        result = {c["name"]: c for c in la.analyze(self.plan, [path], freeze=self.freeze)["contrasts"]}
        content = result["competitor"]["content"]
        self.assertEqual((content["pairs"], content["excluded_parity"], content["parity_flag"]), (0, 3, True))
        self.assertEqual(content["sensitivity_all_pairs"]["pairs"], 3)


if __name__ == "__main__":
    unittest.main()
