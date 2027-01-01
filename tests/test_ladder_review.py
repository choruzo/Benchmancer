"""LS-03 hybrid explanation review: judge records, stratified sample, blinding, agreement, effort."""

import json
import random
import tempfile
import unittest
from pathlib import Path

from benchmancer import ladder as L
from benchmancer import ladder_review as R
from tests.test_ladder import solve

ROOT = Path(__file__).resolve().parents[1]
EXPLAINED = ("regression", "regression_plain", "consolidate", "consolidate_plain", "consolidate_gap")
JUDGE = dict(model_id="judge-model-a", model_version="sha256:0123abcd", model_family="judgefamily",
             prompt_sha256=R.spec()["judge"]["prompt_sha256"], rubric=L.RUBRIC_ID, rubric_sha256=L.RUBRIC_SHA256,
             temperature=0, review=R.SPEC_ID)
EVALUATED = [dict(model_id="evaluated-model-b", model_family="evalfamily")]
WRONG = dict(REGRESSION="PREEXISTING", PREEXISTING="REGRESSION", RELEASE="BLOCK", BLOCK="RELEASE",
             INSUFFICIENT="RELEASE")


def wrong_decision(task):
    good = solve(task)
    w = L.world(task)
    key = next(k for k, kind in w.kinds.items() if kind == "decision")
    return dict(good, **{key: WRONG[good[key]]})


def reply(scores, ambiguous=False):
    return json.dumps(dict(zip(("H1", "H2", "H3", "H4"), scores), ambiguous=ambiguous, rationale="ok"))


def corpus(n=8):
    """Synthetic scored responses of one configuration, with every outcome and judge band."""
    rng, items = random.Random(7), []
    for family in EXPLAINED:
        for seed in range(n):
            task = L.Task(family, seed, 50)
            for variant, obj in (("good", solve(task)), ("wrong", wrong_decision(task)),
                                 ("terse", dict(solve(task), explanation="See the records."))):
                text = json.dumps(obj)
                rid = f"evaluated-model-b/{family}/{seed}/{variant}"
                scores = rng.choice(((2, 2, 1, 1), (1, 1, 0, 1), (0, 0, 0, 0), (2, 1, 1, 1)))
                judge = R.judge_record(rid, reply(scores, rng.random() < 0.15), JUDGE, EVALUATED)
                items.append(dict(response_id=rid, task=dict(family=family, seed=seed, depth=50, lang="en",
                                                             split="eval"),
                                  text=text, assessment=L.assess(text, task), judge=judge,
                                  model="evaluated-model-b", arm="32k"))
    return items


class SpecTests(unittest.TestCase):
    def test_spec_and_prompt_are_pinned_and_frozen(self):
        s = R.spec()
        self.assertEqual(s["judge"]["temperature"], 0)
        self.assertIsNone(s["judge"]["pinned"])
        record = json.loads((ROOT / "examples/ls03/ls03-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["review"]["ladder-review-v1.json"], R.SPEC_SHA256)
        self.assertEqual(record["review"]["ladder-judge-prompt-v1.txt"], s["judge"]["prompt_sha256"])
        self.assertIn("ladder_review.py", record["modules"])

    def test_effort_is_estimated_before_the_campaign(self):
        counts = R.explained_waves(ROOT / "examples/ls03/ls03-eval.json")
        self.assertEqual(sum(counts.values()), R.spec()["effort"]["explanations_per_configuration"])
        self.assertEqual(set(counts), set(EXPLAINED))
        plan = R.planning_effort()
        self.assertEqual(plan["nominal"]["expected"]["items"], 60)
        self.assertEqual(plan["nominal"]["expected"]["hours_per_rater"], 4.35)
        self.assertEqual(plan["upper"]["pessimistic"]["hours_per_rater"], 11.0)

    def test_certification_seeds_are_disjoint_and_not_frozen(self):
        # docs/longserve-ladder-evaluation.md#certification-subset: 30 seeds per cell, 19 cells at 32K.
        chosen = L.seeds("certification", 30)
        self.assertEqual(len(set(chosen)), 30)
        self.assertFalse(set(chosen) & set(L.seeds("eval", L.SEEDS_PER_CELL)))
        self.assertFalse(set(chosen) & set(L.seeds("pilot", 1)))
        record = json.loads((ROOT / "examples/ls03/ls03-freeze.json").read_text(encoding="utf-8"))
        self.assertNotIn("certification", record["seeds"])
        self.assertFalse(set(chosen) & set(record["seeds"]["eval"]))
        waves = [dict(window=32 * 1024, family=f, sessions=1) for f in L.FAMILIES for _ in chosen]
        self.assertEqual((len(waves), L.estimate(waves)["hours"]), (570, 1.57))


class JudgeTests(unittest.TestCase):
    def test_configuration_must_be_pinned_and_independent(self):
        self.assertEqual(R.judge_problems(JUDGE, EVALUATED), [])
        self.assertIn("missing model_version", R.judge_problems(dict(JUDGE, model_version=""), EVALUATED))
        self.assertTrue(R.judge_problems(dict(JUDGE, temperature=0.7)))
        self.assertTrue(R.judge_problems(dict(JUDGE, prompt_sha256="0" * 64)))
        self.assertTrue(R.judge_problems(dict(JUDGE, rubric="ladder-rubric-2")))
        self.assertIn("judge model_id equals an evaluated model",
                      R.judge_problems(dict(JUDGE, model_id="Evaluated-Model-B"), EVALUATED))
        self.assertIn("judge model_family equals an evaluated model",
                      R.judge_problems(dict(JUDGE, model_family="EVALFAMILY"), EVALUATED))
        with self.assertRaises(ValueError):
            R.judge_record("x", reply((2, 2, 1, 1)), dict(JUDGE, model_family="evalfamily"), EVALUATED)

    def test_records_are_provisional_and_banded(self):
        r = R.judge_record("x", reply((2, 2, 1, 1)), JUDGE, EVALUATED)
        self.assertEqual((r["status"], r["definitive"], r["band"], r["total"]), ("provisional", False, "high", 6))
        self.assertEqual(R.judge_record("x", reply((1, 1, 0, 1)), JUDGE)["band"], "mid")
        self.assertEqual(R.judge_record("x", reply((2, 2, 1, 1), True), JUDGE)["band"], "mid")
        self.assertEqual(R.judge_record("x", reply((0, 1, 0, 0)), JUDGE)["band"], "low")
        for bad in ("not json", reply((3, 2, 1, 1)), reply((2, 2, 1, True)), '{"H1": 2}'):
            r = R.judge_record("x", bad, JUDGE)
            self.assertEqual((r["band"], r["scores"]), ("none", None), bad)

    def test_prompt_is_blind_and_complete(self):
        task = L.Task("consolidate", 3, 50)
        text = R.judge_prompt(task, json.dumps(solve(task)))
        w = L.world(task)
        self.assertIn(w.question, text)
        self.assertIn(json.dumps(w.expected, sort_keys=True), text)
        for placeholder in ("{records}", "{question}", "{oracle}", "{answer}", "{explanation}", "{items}"):
            self.assertNotIn(placeholder, text)
        for key in ("H1", "H2", "H3", "H4", L.RUBRIC_ID):
            self.assertIn(key, text)
        with self.assertRaises(ValueError):
            R.judge_prompt(L.Task("chain", 3, 50), "{}")


class SeparationTests(unittest.TestCase):
    """A shallow explanation or a correct justification never compensates a wrong critical decision."""

    def test_wrong_decision_stays_wrong_whatever_else_is_right(self):
        for family in EXPLAINED:
            for seed in range(4):
                task = L.Task(family, seed, 50)
                bad = wrong_decision(task)
                r = L.assess(json.dumps(bad), task)
                self.assertFalse(r["correct"] or r["grounded"] or r["strict"], (family, seed))
                self.assertFalse(r["decision"])
                self.assertIn(r["category"], ("wrong_decision", "unwarranted_answer", "false_abstention"))
                self.assertEqual(r["explanation"]["auto"], 0.0)
                judged = R.attach(r, R.judge_record("x", reply((2, 2, 1, 1)), JUDGE, EVALUATED))
                for key in ("correct", "grounded", "strict", "decision", "factual", "justification", "category"):
                    self.assertEqual(judged[key], r[key], key)
                self.assertEqual(judged["explanation"]["auto"], 0.0)
                self.assertTrue(judged["explanation"]["quality"].startswith("provisional"))

    def test_correct_depends_only_on_decision_and_facts(self):
        task = L.Task("regression", 5, 50)
        good = solve(task)
        for change in (dict(evidence=""), dict(accepted=good["rejected"], rejected=good["accepted"]),
                       dict(explanation=""), dict(evidence="999999999")):
            r = L.assess(json.dumps(dict(good, **change)), task)
            self.assertTrue(r["correct"], change)
            self.assertFalse(r["grounded"], change)
        r = L.assess(json.dumps(dict(good, explanation=".")), task)
        self.assertTrue(r["correct"])
        self.assertEqual(r["explanation"]["auto"], 0.0)
        r = L.assess(json.dumps(dict(good, commit="abcdef0")), task)
        self.assertFalse(r["correct"])

    def test_score_reports_dimensions_separately(self):
        task = L.Task("consolidate", 2, 50)
        rows = [solve(task), wrong_decision(task), dict(solve(task), evidence="")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "responses.jsonl"
            path.write_text("".join(json.dumps(dict(task=dict(family="consolidate", seed=2, depth=50),
                                                    text=json.dumps(r))) + "\n" for r in rows), encoding="utf-8")
            summary = L.score(path)
        self.assertEqual((summary["correct"], summary["grounded"], summary["strict"]), (2, 1, 1))


class SampleTests(unittest.TestCase):
    def setUp(self):
        self.items = corpus()

    def test_sample_is_reproducible_and_order_independent(self):
        a = R.sample(self.items)
        shuffled = self.items[:]
        random.Random(3).shuffle(shuffled)
        b = R.sample(shuffled)
        key = [(i["response_id"], i["overlap"]) for i in a["items"]]
        self.assertEqual(key, [(i["response_id"], i["overlap"]) for i in b["items"]])
        self.assertEqual(a["strata"], b["strata"])
        self.assertEqual(R.packets(a), R.packets(b))

    def test_sample_covers_every_stratum(self):
        selection = R.sample(self.items)
        groups = R.strata(self.items)
        per = R.spec()["sampling"]["min_per_stratum"]
        self.assertGreater(len(groups), 12)
        for key, rows in groups.items():
            got = [i for i in selection["items"] if tuple(i["stratum"]) == key]
            self.assertGreaterEqual(len(got), min(len(rows), per), key)
            self.assertTrue(any(i["overlap"] for i in got), key)
        self.assertGreaterEqual(len(selection["items"]), R.spec()["sampling"]["target_items"])
        chosen = selection["items"]
        self.assertTrue(any(i["outcome"] == "correct" for i in chosen))
        self.assertTrue(any(i["outcome"] == "incorrect" for i in chosen))
        self.assertTrue(any(i["judge"]["ambiguous"] for i in chosen))
        self.assertTrue(any(i["discrepant"] for i in chosen))
        every_discrepant = [i for i in self.items if R._discrepant(dict(i, band=i["judge"]["band"]))]
        self.assertTrue(every_discrepant)

    def test_packets_are_blind_and_overlap_is_double_rated(self):
        selection = R.sample(self.items)
        packets, key = R.packets(selection)
        self.assertEqual(set(packets), {"rater-1", "rater-2"})
        blob = json.dumps(packets)
        for hidden in ("evaluated-model-b", "judge", "32k", "response_id", "auto", "category", "depth", "band"):
            self.assertNotIn(hidden, blob, hidden)
        overlap = {key_ for key_, rid in key.items()
                   if next(i for i in selection["items"] if i["response_id"] == rid)["overlap"]}
        seen = {r: {p["blind_id"] for p in packets[r]} for r in packets}
        self.assertTrue(overlap and overlap <= seen["rater-1"] & seen["rater-2"])
        self.assertEqual(seen["rater-1"] | seen["rater-2"], set(key))
        self.assertEqual(len(key), len(selection["items"]))
        with self.assertRaises(ValueError):
            R.packets(selection, raters=1)


class AgreementTests(unittest.TestCase):
    # Krippendorff (2011), "Computing Krippendorff's alpha-reliability", reliability data example.
    UNITS = list(zip([1, 2, 3, 3, 2, 1, 4, 1, 2, None, None, None],
                     [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, None, 3],
                     [None, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, None],
                     [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, None]))

    def test_krippendorff_alpha_matches_the_reference(self):
        for metric, value in (("nominal", 0.743), ("ordinal", 0.815), ("interval", 0.849)):
            self.assertAlmostEqual(R.krippendorff_alpha(self.UNITS, metric), value, places=3)

    def test_fleiss_kappa_matches_the_reference(self):
        rows = [[0, 0, 0, 0, 14], [0, 2, 6, 4, 2], [0, 0, 3, 5, 6], [0, 3, 9, 2, 0], [2, 2, 8, 1, 1],
                [7, 7, 0, 0, 0], [3, 2, 6, 3, 0], [2, 5, 3, 2, 2], [6, 5, 2, 1, 0], [0, 2, 2, 3, 7]]
        items = [[k for k, c in enumerate(r) for _ in range(c)] for r in rows]
        self.assertAlmostEqual(R.fleiss_kappa(items), 0.210, places=3)

    def test_cohen_kappa(self):
        self.assertEqual(R.cohen_kappa([0, 1, 2], [0, 1, 2]), 1.0)
        self.assertAlmostEqual(R.cohen_kappa([0, 0, 1, 1], [0, 1, 0, 1]), 0.0)
        self.assertAlmostEqual(R.cohen_kappa([0, 1, 2, 2], [0, 1, 2, 1], weights="quadratic"), 0.8)
        self.assertEqual(R.reliability(0.81), "reliable")
        self.assertEqual(R.reliability(0.7), "tentative")
        self.assertEqual(R.reliability(0.5), "unreliable")


if __name__ == "__main__":
    unittest.main()
