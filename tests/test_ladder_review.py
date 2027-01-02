"""LS-03 hybrid explanation review: judge records, stratified sample, blinding, agreement, effort."""

import json
import random
import re
from collections import Counter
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
        self.assertEqual(record["review"]["ladder-review-v9.json"], R.SPEC_SHA256)
        self.assertEqual(record["review"]["ladder-judge-prompt-v1.txt"], s["judge"]["prompt_sha256"])
        self.assertIn("ladder_review.py", record["modules"])

    def test_effort_is_estimated_before_the_campaign(self):
        counts = R.explained_waves(ROOT / "examples/ls03/ls03-eval.json")
        self.assertEqual(sum(counts.values()), R.spec()["effort"]["explanations_per_configuration"])
        self.assertEqual(set(counts), set(EXPLAINED))
        plan = R.planning_effort()
        self.assertEqual(plan["nominal"]["expected"]["items"], 60)
        self.assertEqual(plan["nominal"]["expected"]["hours_per_rater"], 4.35)
        self.assertEqual(R.bounds(), dict(strata=40, items=165, overlap=55))
        self.assertEqual(plan["maximum"]["expected"]["hours_per_rater"], 11.6)
        self.assertEqual(plan["maximum"]["pessimistic"]["hours_per_rater"], 19.33)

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
        self.assertTrue(R.judge_problems(dict(JUDGE, temperature=0.7), EVALUATED))
        self.assertTrue(R.judge_problems(dict(JUDGE, prompt_sha256="0" * 64), EVALUATED))
        self.assertTrue(R.judge_problems(dict(JUDGE, rubric="ladder-rubric-2"), EVALUATED))
        self.assertIn("judge model_id matches an evaluated model",
                      R.judge_problems(dict(JUDGE, model_id="Evaluated-Model-B"), EVALUATED))
        self.assertIn("judge model family matches an evaluated model",
                      R.judge_problems(dict(JUDGE, model_family="EVALFAMILY"), EVALUATED))
        for missing in ((), [dict(model_family="x")], [dict(model_id="alias-only-model")]):
            self.assertIn("the evaluated models must be listed, each with a model_id and a model_family",
                          R.judge_problems(JUDGE, missing))
        for judge, evaluated in (("QwQ-32B", "qwen3.6-35b-a3b"), ("qwq", "Qwen3.6"), ("Mixtral-8x7B", "mistral-small"),
                                 ("codegemma-7b", "gemini-2.5-pro"), ("CodeLlama-34B", "llama-3.1-8b"),
                                 # Distilled, merged or base-model ids count their base families.
                                 ("deepseek-r1-distill-qwen-32b", "Qwen3.6-35B-A3B"),
                                 ("DeepSeek-R1-Distill-Llama-70B-Q4_K_M.gguf", "llama-3.1-8b"),
                                 ("hermes-3-llama-3.1-8b", "llama-3.1-8b"),
                                 ("mymodel-distilled-from-gemma", "gemma-3-27b"),
                                 ("acme-merged-qwen-14b", "qwen3"),
                                 ("Qwen4-35B-A3B", "deepseek-r1-distill-qwen-32b")):
            self.assertIn("judge model family matches an evaluated model",
                          R.judge_problems(dict(JUDGE, model_id=judge, model_family="unrelated"),
                                           [dict(model_id=evaluated, model_family="also-unrelated")]), judge)
        # Same model under another name, quantisation or file format, and families by stem.
        qwen = [dict(model_id="qwen3.6-35b-a3b-q4_k_m.gguf", model_family="qwen3")]
        for judge in (dict(model_id="Qwen3.6-35B-A3B", model_family="Qwen"),
                      dict(model_id="Qwen/Qwen3.6-35B-A3B-AWQ", model_family="other"),
                      dict(model_id="qwen3_6-35b-a3b-iq3_xxs", model_family="x"),
                      dict(model_id="unrelated-judge", model_family="Qwen2.5")):
            self.assertTrue(R.judge_problems(dict(JUDGE, **judge), qwen), judge)
        self.assertEqual(R.normalise_model("Qwen/Qwen3.6-35B-A3B-AWQ"), "qwen3-6-35b-a3b")
        self.assertEqual(R.judge_problems(dict(JUDGE, model_id="deepseek-v4-flash", model_family="deepseek"), qwen), [])
        # Versioned family tokens count by their alphabetic stem (review of ladder-6, M3).
        for name, families in (("DeepSeek-R1-Distill-Qwen2.5-32B", {"deepseek", "qwen"}),
                               ("Qwen2.5-Llama3-Merge", {"qwen", "llama"}),
                               ("Llama-3-8B-Qwen2-merge", {"llama", "qwen"}),
                               ("mistral-nemo-qwen2.5-slerp", {"mistral", "qwen"})):
            self.assertLessEqual(families, R.lineage(name), name)
            other = next(iter(families - {R.family(name)}))
            self.assertIn("judge model family matches an evaluated model",
                          R.judge_problems(dict(JUDGE, model_id=name, model_family="unrelated"),
                                           [dict(model_id=f"{other}-7b", model_family="also-unrelated")]), name)
        # Known family names count as token prefixes too (review of ladder-7, M1), but a short
        # family name inside an unrelated word does not.
        for judge, evaluated in (("QwenLong-L1-32B", "Qwen3.6-35B-A3B"),
                                 ("FuseO1-DeepSeekR1-QwQ-SkyT1-32B", "DeepSeek-R1"),
                                 ("FuseO1-DeepSeekR1-QwQ-SkyT1-32B", "qwen3")):
            self.assertIn("judge model family matches an evaluated model",
                          R.judge_problems(dict(JUDGE, model_id=judge, model_family="unrelated"),
                                           [dict(model_id=evaluated, model_family="also-unrelated")]), judge)
        self.assertIn("qwen", R.lineage("QwenLong-L1-32B"))
        self.assertLessEqual({"deepseek", "qwen"}, R.lineage("FuseO1-DeepSeekR1-QwQ-SkyT1-32B"))
        self.assertNotIn("phi", R.lineage("philosopher-7b"))

    def test_lineage_matches_known_families_inside_tokens_across_digits(self):
        # Review of ladder-8, M1: a known family of four or more letters anywhere inside a token.
        for name, families in (("OpenLLaMA-7B", {"llama"}), ("MetaLlama3-8B", {"llama"}),
                               ("Hermes3Llama-8B", {"llama"}), ("NousHermes2Mixtral", {"mistral"}),
                               ("Llama3Qwen-merge", {"llama", "qwen"}),
                               ("DeepSeekR1DistillQwen-32B", {"deepseek", "qwen"}), ("SkyT1Qwen", {"qwen"})):
            self.assertLessEqual(families, R.lineage(name), name)
        for judge, evaluated in (("Hermes3Llama-8B", "Llama-3.1-8B"), ("SkyT1Qwen", "Qwen3.6-35B-A3B"),
                                 ("NousHermes2Mixtral", "Mistral-7B"), ("OpenLLaMA-7B", "llama3")):
            self.assertIn("judge model family matches an evaluated model",
                          R.judge_problems(dict(JUDGE, model_id=judge, model_family="unrelated"),
                                           [dict(model_id=evaluated, model_family="also-unrelated")]), judge)
        self.assertEqual(R.lineage("philosopher-7b") & {"phi", "llama", "qwen"}, set())
        record = R.judge_record("x", reply((2, 2, 1, 1)), JUDGE, EVALUATED)
        self.assertEqual(record["independent_of"], EVALUATED)
        with self.assertRaises(ValueError):
            R.judge_record("x", reply((2, 2, 1, 1)), dict(JUDGE, model_family="evalfamily"), EVALUATED)

    def test_lineage_maps_same_vendor_aliases_and_short_families_as_tokens(self):
        # Review of ladder-9, M2: same-vendor names through family_aliases, and families shorter
        # than four letters as whole tokens or camel-case parts.
        for name, families in (("GLM-4-9B-Chat", {"glm"}), ("ChatGLM3-6B", {"glm"}), ("TinyPhi", {"phi"}),
                               ("MiniGPT4", {"llama"}), ("CodeGeeX4-ALL-9B", {"glm"}), ("Yi-1.5-34B", {"yi"})):
            self.assertLessEqual(families, R.lineage(name), name)
        for judge, evaluated in (("GLM-4-9B-Chat", "ChatGLM3-6B"), ("ChatGLM3-6B", "glm-4-9b"),
                                 ("TinyPhi", "Phi-3-mini"), ("MiniGPT4", "vicuna-13b")):
            self.assertIn("judge model family matches an evaluated model",
                          R.judge_problems(dict(JUDGE, model_id=judge, model_family="unrelated"),
                                           [dict(model_id=evaluated, model_family="also-unrelated")]), judge)
        # Short families never match inside a word; known false positives of the four-letter rule
        # fail safe (documented in the spec's independence_limitation).
        for name in ("philosopher-7b", "Philosopher-7B", "yielding-3b", "Glmx", "egpt-2"):
            self.assertEqual(R.lineage(name) & {"phi", "yi", "glm", "openai"}, set(), name)
        self.assertIn("llama", R.lineage("ollama-7b"))
        self.assertIn("qwen", R.lineage("Marcoroni-7B"))
        self.assertIn("ollama", R.spec()["judge"]["independence_limitation"])

    def test_lineage_aliases_of_the_ladder10_review(self):
        # Review of ladder-10, M1: MiniGPT4 is llama (not openai); command and aya are cohere,
        # llava is llama, internvl is internlm and moonshot is kimi, in both directions.
        self.assertEqual(R.lineage("MiniGPT4"), {"llama"})
        self.assertNotIn("openai", R.lineage("MiniGPT-4"))
        pairs = (("MiniGPT4", "vicuna-13b"), ("MiniGPT4", "Llama-3.1-8B"), ("Vicuna-7B-v1.5", "llama-2-7b"),
                 ("command-r-plus", "cohere-embed"), ("aya-23-8B", "command-r"), ("Aya-Expanse-32B", "cohere"),
                 ("llava-v1.6-34b", "Llama-3-8B"), ("LLaVA-NeXT", "llama"), ("InternVL2-8B", "internlm2-chat"),
                 ("internlm2_5-7b", "InternVL2-26B"), ("Kimi-K2", "moonshot-v1-8k"), ("moonshot-v1-32k", "kimi"))
        for a, b in pairs:
            for judge, evaluated in ((a, b), (b, a)):
                self.assertIn("judge model family matches an evaluated model",
                              R.judge_problems(dict(JUDGE, model_id=judge, model_family="unrelated"),
                                               [dict(model_id=evaluated, model_family="also-unrelated")]),
                              (judge, evaluated))
        # The reviewer's no-false-positive cases: olmo is not o1, dolphin is not phi, and a
        # runtime-prefixed qwen id is qwen, not llama.
        for judge, evaluated in (("OLMo-2-7B", "o1-mini"), ("olmo-7b", "o1"), ("dolphin-2.9", "Phi-3-mini"),
                                 ("Dolphin-Mistral", "phi-4"), ("ollama/qwen2.5:7b", "Llama-3.1-8B"),
                                 ("ollama/qwen2.5-7b", "llama-2-7b")):
            for j, e in ((judge, evaluated), (evaluated, judge)):
                self.assertNotIn("judge model family matches an evaluated model",
                                 R.judge_problems(dict(JUDGE, model_id=j, model_family="unrelated"),
                                                  [dict(model_id=e, model_family="also-unrelated")]), (j, e))
        self.assertIn("qwen", R.lineage("ollama/qwen2.5:7b"))

    def test_records_are_provisional_and_banded(self):
        r = R.judge_record("x", reply((2, 2, 1, 1)), JUDGE, EVALUATED)
        self.assertEqual((r["status"], r["definitive"], r["band"], r["total"]), ("provisional", False, "high", 6))
        self.assertEqual(R.judge_record("x", reply((1, 1, 0, 1)), JUDGE, EVALUATED)["band"], "mid")
        self.assertEqual(R.judge_record("x", reply((2, 2, 1, 1), True), JUDGE, EVALUATED)["band"], "mid")
        self.assertEqual(R.judge_record("x", reply((0, 1, 0, 0)), JUDGE, EVALUATED)["band"], "low")
        for bad in ("not json", reply((3, 2, 1, 1)), reply((2, 2, 1, True)), '{"H1": 2}'):
            r = R.judge_record("x", bad, JUDGE, EVALUATED)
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

    def test_identifiers_do_not_count_as_prose(self):
        task = L.Task("regression", 4, 50)
        good = solve(task)
        w = L.world(task)
        cited = " ".join(f"REF {r}" for r in sorted(set(w.expected["evidence"].split(",")) |
                                                    set(w.expected["accepted"].split(",")) |
                                                    set(w.expected["rejected"].split(","))))
        idents = " ".join(L.IDENT.findall(w.text)[:14]) + " REGRESSION PREEXISTING"
        r = L.assess(json.dumps(dict(good, explanation=f"{cited} {idents} {w.anchors['subject'][0]}")), task)
        self.assertFalse(r["explanation"]["items"]["A6"])
        self.assertLess(r["explanation"]["auto"], 1.0)
        self.assertEqual(L.prose_words("T-01BD8DCE build-edb5c5 svc-abcdef 5d6d3ba r221 capacity=42 REF NONE"), 0)
        self.assertEqual(L.prose_words("The read-only header commit lowercases values."), 6)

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
        # Records are in REF order, so the rank of the primary record does not reveal the depth.
        for packet in packets.values():
            for item in packet:
                numbers = [int(re.search(r"\[REF (\d+)\]", r)[1]) for r in item["records"]]
                self.assertEqual(numbers, sorted(numbers))
        self.assertEqual(len(key), len(selection["items"]))
        with self.assertRaises(ValueError):
            R.packets(selection, raters=1)

    def test_record_order_does_not_reveal_the_depth(self):
        ranks = {d: Counter() for d in (5, 50, 95)}
        for d in ranks:
            for seed in range(60):
                w = L.world(L.Task("regression", seed, d))
                primary = next(r["ref"] for r in w.rows if "primary" in r["tags"])
                ranks[d][[re.search(r"\[REF (\d+)\]", x)[1] for x in R._records(w)].index(primary)] += 1
        # Without sorting, the primary record is first at depth 5 and last at depth 95 in every seed.
        for d in ranks:
            self.assertLess(max(ranks[d].values()), 30, (d, ranks[d]))


class BoundTests(unittest.TestCase):
    """sample() never exceeds bounds(), and the bound is reached."""

    @staticmethod
    def synthetic(rng, n):
        items = []
        for i in range(n):
            family = rng.choice(R.EXPLAINED_FAMILIES)
            correct = rng.random() < 0.5
            band = rng.choice(R.BANDS)
            auto = rng.choice((0.0, 1.0, 5 / 6, 0.5)) if correct else 0.0
            judge = None if band == "none" else dict(band=band, ambiguous=band == "mid" and rng.random() < 0.5)
            items.append(dict(response_id=f"r{i:04d}", task=dict(family=family),
                              assessment=dict(correct=correct, explanation=dict(auto=auto)), judge=judge))
        return items

    def test_random_corpora_stay_within_the_bound(self):
        top = R.bounds()
        rng = random.Random(11)
        for _ in range(150):
            items = self.synthetic(rng, rng.choice((5, 40, 120, 230)))
            got = R.sample(items)["items"]
            self.assertLessEqual(len(got), top["items"])
            self.assertLessEqual(sum(i["overlap"] for i in got), top["overlap"])

    def test_the_bound_is_reached(self):
        items, i = [], 0
        for family in R.EXPLAINED_FAMILIES:
            for correct in (True, False):
                for band in R.BANDS:
                    for _ in range(8):
                        auto = (1.0 if band == "low" else 0.0) if correct else 0.0
                        judge = None if band == "none" else dict(band=band, ambiguous=band == "mid")
                        items.append(dict(response_id=f"r{i:04d}", task=dict(family=family), judge=judge,
                                          assessment=dict(correct=correct, explanation=dict(auto=auto))))
                        i += 1
        got = R.sample(items)["items"]
        self.assertEqual((len(got), sum(x["overlap"] for x in got)), (165, 55))

    def test_ambiguous_items_have_their_own_minimum(self):
        rng = random.Random(5)
        items = self.synthetic(rng, 230)
        for row in items:
            if row["judge"] and row["judge"]["band"] == "mid":
                row["judge"]["ambiguous"] = int(row["response_id"][1:]) % 4 == 0
        chosen = R.sample(items)["items"]
        for key, rows in R.strata(items).items():
            amb = sum(R._ambiguous(r) for r in rows)
            got = sum(R._ambiguous(r) for r in chosen if tuple(r["stratum"]) == key)
            self.assertGreaterEqual(got, min(amb, 2), key)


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

    def test_undefined_agreement_is_not_estimable(self):
        self.assertIsNone(R.cohen_kappa([1, 1, 1], [1, 1, 1], weights="quadratic"))
        self.assertIsNone(R.cohen_kappa([2, 2], [2, 2]))
        self.assertIsNone(R.fleiss_kappa([[1, 1], [1, 1]]))
        self.assertIsNone(R.krippendorff_alpha([[0, 0], [0, 0]], "ordinal"))
        self.assertEqual(R.reliability(None), "not estimable")

    def test_missing_ratings_are_dropped(self):
        a, b = [0, 1, None, 2, 2], [0, 1, 2, None, 2]
        self.assertEqual(R.complete_pairs(a, b), dict(used=3, dropped=2))
        self.assertEqual(R.cohen_kappa(a, b), R.cohen_kappa([0, 1, 2], [0, 1, 2]))
        with self.assertRaises(ValueError):
            R.cohen_kappa([None], [1])


if __name__ == "__main__":
    unittest.main()
