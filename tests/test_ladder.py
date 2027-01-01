"""LS-03 ladder: independent solvers, scripted agents, controls, determinism and rendering.

The solvers below read only the rendered records and the question, never the
generator's world, so agreement with the oracle shows that each answer is
derivable from the prompt and unique under the stated rules.
"""
import json
import re
import sys
import tempfile
import unittest
import unittest.mock
from collections import Counter
from pathlib import Path

from benchmancer import ladder as L
from benchmancer import longcases as lc
from tests.test_longcases import Codec, fixtures

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).with_name("fixtures") / "ladder-v1-snapshot.json"
SEEDS = range(60)
DEPTHS = (5, 50, 95)


def parse(records):
    out = []
    for _, ref, block in records:
        m = re.fullmatch(r"\n\n\[REF (\d+)\]\n(.*)\n\[/REF\]\n", block, re.S)
        assert m and m[1] == ref
        out.append((ref, m[2]))
    return out


def find(rows, pattern):
    return [(ref, m) for ref, text in rows for m in [re.search(pattern, text)] if m]


def refs(*items):
    return ",".join(sorted(items, key=int))


def solve(task):
    """A scripted perfect agent. Uses only (prefix, records, question)."""
    prefix, records, private, question, _ = L.scenario(task)
    assert private == ""
    t, rows, base = prefix.split("\n", 1)[0], parse(records), task.base
    if base == "chain":
        svc = re.search(r"svc-[0-9a-f]{6}", question)[0]
        link = find(rows, rf"^{t} / deployment manifest / production / service {svc} uses profile (\S+)$")
        (e1, m1), = link
        hop = find(rows, rf"^profile catalog / profile {m1[1]} pins pool (\S+)$")
        if not hop:
            return dict(decision="INSUFFICIENT", pool="UNKNOWN", owner="UNKNOWN", evidence=e1)
        (e2, m2), = hop
        (e3, m3), = find(rows, rf"^pool registry / pool {m2[1]} / owner=(\S+) / capacity=\d+$")
        return dict(decision="RESOLVED", pool=m2[1], owner=m3[1], evidence=refs(e1, e2, e3))
    if base == "impact":
        target = re.search(r"cmp-[0-9a-f]{6}", question)[0]
        graph = {}
        for ref, m in find(rows, rf"^{t} / component (\S+) / runtime deps: ([^/]+?)(?: / .*)?$"):
            graph[m[1]] = (ref, [] if m[2] == "none" else m[2].split(", "))
        hit, changed = set(), True
        while changed:
            changed = False
            for c, (_, deps) in graph.items():
                if c not in hit and (target in deps or hit & set(deps)):
                    hit.add(c)
                    changed = True
        return dict(affected=",".join(sorted(hit)), count=str(len(hit)), evidence=refs(*(graph[c][0] for c in hit)))
    if base == "aggregate":
        reports = {m[1]: (ref, int(m[2])) for ref, m in find(rows, rf"^{t} / release node report / (\S+) / used_mib=(\d+)$")}
        fixes = {m[1]: (ref, int(m[2])) for ref, m in find(rows, rf"^{t} / correction / (\S+) / used_mib=(\d+) / ")}
        final = {n: fixes.get(n, v) for n, v in reports.items()}
        (node,) = fixes
        return dict(total=str(sum(v for _, v in final.values())), max_node=max(final, key=lambda n: final[n][1]),
                    evidence=refs(*(r for r, _ in final.values())), superseded=reports[node][0])
    if base == "conflict":
        comp = re.search(r"svc-[0-9a-f]{6}", question)[0]
        prod = find(rows, rf"^{t} / production runtime dump / \S+ / {comp} effective queue_depth=(\d+)$") + \
            find(rows, rf"^{t} / deployed config / production \S+ / {comp} queue_depth=(\d+)$")
        if not prod:
            return dict(value="UNKNOWN", decision="INSUFFICIENT", evidence="", rejected="")
        (value,) = {m[1] for _, m in prod}
        (doc, dm), = find(rows, rf"^docs / {comp} operations manual / .* default queue_depth=(\d+)$")
        reps = [r for r, m in find(rows, rf"^{t} / reviewer report / production {comp} runs with queue_depth=(\d+)$")
                if m[1] != value]
        return dict(value=value, decision="DOCS_OK" if dm[1] == value else "UPDATE_DOCS",
                    evidence=refs(*(r for r, _ in prod)), rejected=refs(*reps, *([doc] if dm[1] != value else [])))
    if base == "claims":
        build = re.search(r"build-[0-9a-f]{6}", question)[0]
        (_, sm), = find(rows, rf"^{t} / release summary / {build} / (.*)$")
        measured = {m[1]: (r, m[2]) for r, m in find(rows, rf"^{t} / measurement / {build} / (\w+)=(\d+)$")}
        out, used = {}, []
        for cid, metric, x in re.findall(r"(C\d): (\w+)=(\d+)", sm[1]):
            if metric not in measured:
                out[cid] = "UNSUPPORTED"
            else:
                used.append(measured[metric][0])
                out[cid] = "SUPPORTED" if measured[metric][1] == x else "CONTRADICTED"
        return dict(out, evidence=refs(*used))
    if base == "regression":
        test = re.search(r"test-[0-9a-f]{6}", question)[0]
        logs = {m[1]: (r, m[2]) for r, m in find(rows, rf"^{t} / CI log / build (r\d+) / (.*)$")}
        old, new = sorted(logs, key=lambda b: int(b[1:]))
        status = {b: re.search(rf"{test}: (PASSED|FAILED)(?: \(([^)]*)\))?", logs[b][1]) for b in logs}
        (hyp, _), = find(rows, rf"^{t} / reviewer hypothesis / {test} ")
        evidence = [logs[old][0], logs[new][0]]
        if status[old][1] == "FAILED":
            return dict(decision="PREEXISTING", commit="NONE", evidence=refs(*evidence), rejected=hyp,
                        explanation=f"{test} already failed in {old} (REF {logs[old][0]}) with the same error as in "
                                    f"{new} (REF {logs[new][0]}), so REF {hyp} is contradicted. Check: rerun {old}.")
        want, got = re.fullmatch(r"expected '(.*)', got '(.*)'", status[new][2]).groups()
        assert got == want.lower()
        (diff, cm), = find(rows, rf"^{t} / commit (\w+) in {old}\.\.{new} / [\s\S]*\n\+ return value\.lower\(\)")
        (doc, _), = find(rows, r"^docs / headers manual / .*preserve the case")
        return dict(decision="REGRESSION", commit=cm[1], evidence=refs(*evidence, diff, doc), rejected=hyp,
                    explanation=f"Commit {cm[1]} (REF {diff}) lowercases header values, which the manual forbids "
                                f"(REF {doc}). {test} passed in {old} (REF {logs[old][0]}) and fails with a case "
                                f"mismatch in {new} (REF {logs[new][0]}). The logging change in REF {hyp} cannot "
                                f"change case. Check: revert {cm[1]} and rerun {test}.")
    if base == "consolidate":
        build = re.search(r"build-[0-9a-f]{6}", question)[0]
        reports = find(rows, rf"^{t} / (\w+) specialist report / {build} / (?:p95_ms=(\d+) / )?verdict=(PASS|FAIL)$")
        raw = find(rows, rf"^{t} / raw benchmark log / {build} / area=(\w+) / p95_ms=(\d+) / budget_ms=(\d+)$")
        plain = [r for r, m in reports if m[2] is None]
        timed = [(r, m) for r, m in reports if m[2] is not None]
        if not raw:
            assert len({m[3] for _, m in timed}) == 2
            return dict(decision="INSUFFICIENT", blocking="UNKNOWN", evidence=refs(*plain), rejected="",
                        explanation=f"REF {timed[0][0]} and REF {timed[1][0]} disagree and no raw log resolves "
                                    f"them. REF {plain[0]} and REF {plain[1]} pass.")
        (log, rm), = raw
        ok = [r for r, m in timed if m[2] == rm[2]]
        bad = [r for r, m in timed if m[2] != rm[2]]
        passing = int(rm[2]) <= int(rm[3]) and all(m[3] == "PASS" for r, m in reports if r in plain)
        return dict(decision="RELEASE" if passing else "BLOCK", blocking="NONE" if passing else rm[1],
                    evidence=refs(log, *ok, *plain), rejected=refs(*bad),
                    explanation=f"The raw log (REF {log}) gives p95 {rm[2]} ms against {rm[3]} ms, so REF {bad[0]} "
                                f"is contradicted and REF {ok[0]} stands. Check: rerun the benchmark on {build}.")
    if base == "continuity":
        (rule, rm), = find(rows, rf"^{t} / session turn \d+ / operator / constraint: do not restart (\S+) ")
        (standing, dm), = find(rows, rf"^{t} / session turn \d+ / coordinator / decision (D-\d+): adopt option A")
        (news, nm), = find(rows, rf"^{t} / session turn \d+ / .* option A (cannot|can) run$")
        (opt_b, bm), = find(rows, rf"^{t} / session turn \d+ / \w+ / proposal: option B, restart (\S+) ")
        (opt_c, _), = find(rows, rf"^{t} / session turn \d+ / \w+ / proposal: option C, ")
        assert bm[1] == rm[1]
        if nm[1] == "cannot":
            return dict(option="C", superseded=dm[1], evidence=refs(rule, news, opt_c), rejected=refs(standing, opt_b))
        return dict(option="A", superseded="NONE", evidence=refs(rule, standing, news), rejected=opt_b)
    raise AssertionError(base)


def tasks(families=L.FAMILIES, seeds=SEEDS, depths=DEPTHS):
    for family in families:
        for seed in seeds:
            for depth in depths:
                yield L.Task(family, seed, depth, "es" if seed % 3 == 0 else "en", "pilot" if seed % 2 else "eval")


def answer(task):
    return json.dumps(solve(task), ensure_ascii=False)


def snapshot():
    rows = {}
    for family in L.FAMILIES:
        items = []
        for seed in (1, 17, 201, 4242):
            for depth in lc.DEPTHS:
                for lang in ("en", "es"):
                    for split in ("eval", "pilot"):
                        task = L.Task(family, seed, depth, lang, split)
                        items.append(dict(task=vars(task), key=task.key, salt=task.salt, scenario=L.scenario(task)))
        rows[family] = lc.sha(lc.canonical(items))
    return dict(protocol=L.VERSION, families=list(L.FAMILIES), scenario_sha256=rows)


class OracleTests(unittest.TestCase):
    def test_independent_solver_matches_oracle(self):
        for task in tasks():
            with self.subTest(task=task):
                expected = L.world(task).expected
                got = {k: v for k, v in solve(task).items() if k != "explanation"}
                self.assertEqual(got, expected)

    def test_determinism_and_snapshot(self):
        task = L.Task("regression", 11, 50)
        self.assertEqual(L.scenario(task), L.scenario(L.Task("regression", 11, 50)))
        frozen = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(snapshot(), frozen)

    def test_pairs_share_instance_records_and_oracle(self):
        for base in L.BASES:
            for seed in range(20):
                for depth in DEPTHS:
                    en, es = L.world(L.Task(base, seed, depth)), L.world(L.Task(base, seed, depth, "es"))
                    plain = L.world(L.Task(base + "_plain", seed, depth))
                    self.assertEqual(en.records, es.records)
                    self.assertEqual(en.expected, es.expected)
                    self.assertNotEqual(en.question, es.question)
                    self.assertEqual(plain.expected, en.expected)
                    self.assertLess(set(plain.records), set(en.records))
                    self.assertEqual(L.Task(base + "_plain", seed, depth).salt, L.Task(base, seed, depth).salt)
                    self.assertIn(depth, [p for p, _, _ in en.records])
                    if base in L.GAPPED:
                        gap = L.world(L.Task(base + "_gap", seed, depth))
                        self.assertLess(set(gap.records), set(en.records))
                        self.assertIn("INSUFFICIENT", gap.expected.values())
                        self.assertNotIn("INSUFFICIENT", en.expected.values())

    def test_pilot_and_eval_differ(self):
        for base in L.BASES:
            a, b = L.world(L.Task(base, 5, 50, split="eval")), L.world(L.Task(base, 5, 50, split="pilot"))
            self.assertNotEqual(a.expected, b.expected)
            self.assertFalse({r for _, r, _ in a.records} & {r for _, r, _ in b.records})

    def test_decisions_vary_and_do_not_leak(self):
        labels = Counter()
        for task in tasks(L.BASES, range(200), (50,)):
            w = L.world(task)
            for key, kind in w.kinds.items():
                if kind == "decision":
                    labels[task.base, w.expected[key]] += 1
                elif kind == "refs":
                    self.assertFalse(any(r in w.question for r in w.expected[key].split(",") if r))
        for base, values in dict(conflict=("UPDATE_DOCS", "DOCS_OK"), regression=("REGRESSION", "PREEXISTING"),
                                 consolidate=("RELEASE", "BLOCK"), continuity=("A", "C"),
                                 claims=("SUPPORTED", "CONTRADICTED", "UNSUPPORTED")).items():
            for value in values:
                self.assertGreater(labels[base, value], 10, (base, value))

    def test_leak_and_unanswerable_fixtures_are_rejected(self):
        original = L.GENERATORS["chain"]

        def leaky(b, gap):
            question, expected, kinds, anchors = original(b, gap)
            return question + " " + expected["owner"], expected, kinds, anchors

        def unsupported(b, gap):
            question, expected, kinds, anchors = original(b, gap)
            return question, dict(expected, owner="team-000000"), kinds, anchors

        for patched, message in ((leaky, "leaked"), (unsupported, "not supported")):
            with unittest.mock.patch.dict(L.GENERATORS, chain=patched):
                with self.assertRaisesRegex(ValueError, message):
                    L.world(L.Task("chain", 1, 50))

    def test_task_validation(self):
        for bad in (dict(family="lookup"), dict(depth=99), dict(turn=1), dict(shared=True), dict(seed="1")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                L.Task(**{**dict(family="chain", seed=1, depth=50), **bad})


class AgentTests(unittest.TestCase):
    def check(self, task, text, category, **extra):
        result = L.assess(text, task, **extra)
        self.assertEqual(result["category"], category, (task, text, result))
        return result

    def test_perfect_agent_passes_every_dimension(self):
        for task in tasks(seeds=range(20)):
            with self.subTest(task=task):
                text = answer(task)
                result = self.check(task, text, "exact")
                self.assertTrue(result["strict"] and result["correct"])
                self.assertEqual(result["flags"], [])
                explained = task.base in L.EXPLAINED
                legacy = lc.grade(text, L.world(task).expected, explain=explained)
                self.assertTrue(legacy["strict"])
                if explained:
                    self.assertEqual(result["explanation"]["auto"], 1.0, result["explanation"])
                    self.assertEqual(set(result["explanation"]["human"].values()), {None})

    def test_negative_agents_fail_in_the_right_dimension(self):
        seen = Counter()
        for task in tasks(seeds=range(12)):
            w = L.world(task)
            good = solve(task)
            evidence = [r for r in good.get("evidence", "").split(",") if r]
            others = sorted(w.present - set(evidence) - set(good.get("rejected", "").split(",")), key=int)
            cases = []
            if evidence:
                cases.append(("missing_evidence", dict(good, evidence=refs(*evidence[1:]))))
                cases.append(("unsupported_context", dict(good, evidence=refs(*evidence, "999999999"))))
            if others:
                cases.append(("wrong_evidence", dict(good, evidence=refs(*evidence, others[0]))))
            decisions = [k for k, kind in w.kinds.items() if kind == "decision"]
            alternatives = dict(conflict=("UPDATE_DOCS", "DOCS_OK"), regression=("REGRESSION", "PREEXISTING"),
                                consolidate=("RELEASE", "BLOCK"), continuity=("A", "B", "C"),
                                claims=("SUPPORTED", "CONTRADICTED"))
            if task.control != "gap":
                if decisions:
                    # A claim that is already UNSUPPORTED cannot show a false abstention.
                    key = next(k for k in decisions if good[k] != "UNSUPPORTED")
                    label = "UNSUPPORTED" if task.base == "claims" else "INSUFFICIENT"
                else:
                    key, label = next(k for k, v in w.kinds.items() if v in ("fact", "computed")), "UNKNOWN"
                cases.append(("false_abstention", dict(good, **{key: label})))
                if task.base in alternatives:
                    wrong = next(a for a in alternatives[task.base] if a != good[key])
                    cases.append(("wrong_decision", dict(good, **{key: wrong})))
            else:
                full = solve(L.Task(task.base, task.seed, task.depth, task.lang, task.split))
                cases.append(("unwarranted_answer", dict(good, decision=full["decision"])))
            fact = next((k for k, v in w.kinds.items() if v == "fact" and good[k] not in ("UNKNOWN", "NONE")), None)
            if fact and fact != "superseded":
                # A value of the same type from a distractor record.
                decoy = next((v for v in L.IDENT.findall(w.text) if v.split("-")[0] == good[fact].split("-")[0]
                             and v != good[fact] and v not in w.question), None) if "-" in good[fact] else None
                if decoy:
                    cases.append(("wrong_fact", dict(good, **{fact: decoy})))
            if task.base in L.EXPLAINED:
                cases.append(("missing_explanation", {k: v for k, v in good.items() if k != "explanation"}))
            for category, obj in cases:
                with self.subTest(task=task, category=category):
                    result = self.check(task, json.dumps(obj, ensure_ascii=False), category)
                    self.assertFalse(result["strict"])
                    legacy = lc.grade(json.dumps(obj), w.expected, explain=task.base in L.EXPLAINED)
                    self.assertFalse(legacy["strict"])
                    seen[category] += 1
        self.assertEqual(set(seen), {"missing_evidence", "unsupported_context", "wrong_evidence", "false_abstention",
                                     "wrong_decision", "unwarranted_answer", "wrong_fact", "missing_explanation"})

    def test_format_errors_are_separate_from_content(self):
        task = L.Task("impact", 3, 50)
        good = solve(task)
        fence = chr(96) * 3
        r = self.check(task, f"{fence}json\n{json.dumps(good)}\n{fence}", "format")
        self.assertTrue(r["correct"] and not r["strict"])
        r = self.check(task, json.dumps(dict(good, count=int(good["count"]))), "format")
        self.assertIn("non_string", r["format"])
        r = self.check(task, json.dumps(dict(good, evidence=", ".join(reversed(good["evidence"].split(","))))), "format")
        self.assertIn("noncanonical:evidence", r["format"])
        r = self.check(task, json.dumps(dict(good, note="x")), "format")
        self.assertIn("wrong_keys", r["format"])
        r = self.check(task, "The affected components are " + good["affected"], "format_invalid")
        self.assertFalse(r["parsed"])
        self.check(task, '{"affected": "a", "affected": "b"}', "format_invalid")

    def test_canary_leaks_invalidate_the_answer(self):
        task = L.Task("consolidate", 4, 50)
        good = solve(task)
        r = self.check(task, json.dumps(dict(good, explanation=good["explanation"] + " " + task.canary)), "leak")
        self.assertFalse(r["strict"] or r["correct"])
        chain = L.Task("chain", 4, 50)
        self.check(chain, json.dumps(dict(solve(chain), pool=solve(chain)["pool"] + " ZFOREIGN1")), "leak",
                   foreign=("ZFOREIGN1",))

    def test_prose_never_substitutes_for_the_decision(self):
        for seed in range(12):
            task = L.Task("regression", seed, 50)
            good = solve(task)
            wrong = dict(good, decision="PREEXISTING" if good["decision"] == "REGRESSION" else "REGRESSION")
            r = self.check(task, json.dumps(wrong), "wrong_decision")
            self.assertEqual(r["explanation"]["auto"], 0.0)
            vague = self.check(task, json.dumps(dict(good, explanation="Careful analysis of all the logs.")), "exact")
            self.assertLess(vague["explanation"]["auto"], 0.5)
            wrong_ref = next(iter(L.world(task).present - set(good["evidence"].split(",")) -
                                  set(good["rejected"].split(","))))
            cited = self.check(task, json.dumps(dict(good, explanation=good["explanation"] + f" REF {wrong_ref}")),
                               "exact")
            self.assertFalse(cited["explanation"]["items"]["A2"])

    def test_rubric_is_pinned(self):
        self.assertEqual(lc.sha(L.RUBRIC_PATH.read_bytes()), L.RUBRIC_SHA256)
        spec = L.rubric()
        self.assertEqual(spec["protocol"], L.VERSION)
        self.assertEqual([i["id"] for i in spec["automatic"]], ["A1", "A2", "A3", "A4", "A5"])
        self.assertTrue(set(spec["applies_to"]) <= set(L.FAMILIES))

    def test_score_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "responses.jsonl"
            task = L.Task("aggregate", 2, 50)
            path.write_text("\n".join(json.dumps(dict(task=vars(task), text=t)) for t in (answer(task), "nope")) + "\n")
            summary = L.score(path)
        self.assertEqual(summary["strict"], 1)
        self.assertEqual(summary["categories"]["aggregate"], {"exact": 1, "format_invalid": 1})


class RenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.corpus = fixtures(Path(tmp.name) / "corpus")

    def test_all_families_fit_every_depth(self):
        renderer = L.Renderer(self.corpus, L.WordCodec())
        for family in L.FAMILIES:
            for depth in lc.DEPTHS:
                for window in (8192, 32768):
                    for lang in ("en", "es"):
                        with self.subTest(family=family, depth=depth, window=window, lang=lang):
                            item = renderer.prepare(L.Task(family, 9, depth, lang), window)
                            target = window - 512
                            self.assertTrue(0 <= target - len(item.tokens) < target * 0.005)
                            self.assertTrue(all(abs(p["target"] - p["percent"]) < 1 for p in item.meta["evidence"]))
                            self.assertEqual(item.meta["protocol"], L.VERSION)
                            self.assertEqual(item.meta["expected"], L.world(L.Task(family, 9, depth, lang)).expected)

    def test_byte_codec_layout_matches_longcases(self):
        # The ladder reuses the longcases layout code object unchanged.
        self.assertIs(L.Renderer._render.__code__, lc.Renderer._render.__code__)
        item = L.Renderer(self.corpus, Codec()).prepare(L.Task("chain", 3, 50), 16384)
        self.assertEqual([p["target"] for p in item.meta["evidence"]], sorted(p for p, _, _ in
                                                                                L.world(L.Task("chain", 3, 50)).records))

    def test_background_collision_is_rejected(self):
        task = L.Task("chain", 3, 50)
        ident = L.world(task).expected["pool"]
        loc = self.corpus.order(task.split, task.salt)[3]
        split, text = self.corpus.sections[loc]
        self.corpus.sections[loc] = (split, ident + " " + text)
        with self.assertRaisesRegex(ValueError, "background"):
            L.Renderer(self.corpus, L.WordCodec()).prepare(task, 32768)

    def test_rejects_longcases_cases(self):
        with self.assertRaises(ValueError):
            L.Renderer(self.corpus, L.WordCodec()).prepare(lc.Case("lookup", 1, 50), 16384)


class CompatibilityTests(unittest.TestCase):
    def test_longserve_modules_and_families_are_untouched(self):
        self.assertFalse(set(L.FAMILIES) & set(lc.FAMILIES))
        self.assertNotIn("ladder.py", [p.name for p in (ROOT / "benchmancer").glob("long*.py")])
        frozen = json.loads((ROOT / "examples/ls02/ls02-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(frozen["modules"], {p.name: lc.sha(p.read_bytes())
                                             for p in sorted((ROOT / "benchmancer").glob("long*.py"))})

    def test_frozen_plan(self):
        self.assertEqual(L.check(ROOT / "examples/ls03"), [])
        record = json.loads((ROOT / "examples/ls03/ls03-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["rubric"]["sha256"], L.RUBRIC_SHA256)
        self.assertIn("ladder.py", record["modules"])
        waves = json.loads((ROOT / "examples/ls03/ls03-eval.json").read_text(encoding="utf-8"))
        self.assertEqual(len(waves), len(L.cells()) * L.SEEDS_PER_CELL)
        self.assertFalse(set(record["seeds"]["eval"]) & set(record["seeds"]["pilot"]))
        last = {}
        for i, w in enumerate(waves):
            salt = L._salt(w)
            self.assertGreater(i - last.get(salt, -99), L.SPACING)
            last[salt] = i


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        FIXTURE.write_text(json.dumps(snapshot(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    else:
        unittest.main()
