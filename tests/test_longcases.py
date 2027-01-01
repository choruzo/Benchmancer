"""Corpus rendering, edit boundaries and grading."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmancer import longcases as lc


class Codec:
    def text(self, text):
        return list(text.encode())

    def decode(self, tokens):
        return bytes(tokens).decode(errors="replace")

    def chat(self, messages):
        return self.text("\n".join(f"{r['role']}\n{r['content']}" for r in messages))


def fixtures(path):
    sections = []
    for split in ("eval", "pilot"):
        for i in range(120):
            kind = ("code", "docs", "bench")[i % 3]
            text = "\n".join(f"Exhibit {i}, row {j} gives {lc.sha(str((i, j)))}." for j in range(15))
            sections.append([split, f"{kind}/{split}/{i}", "blob", text])
    facts = {s: dict(variable=s.upper() + "_VAR", label=s + " label", default=str(i),
                     code=s + " code", manual=s + " docs") for i, s in enumerate(("disk_mib", "park_mib", "requested"))}
    raw = lc.canonical(dict(version=lc.VERSION, inventory={}, sections=sections, facts=facts))
    path.write_text(raw, encoding="utf-8")
    with patch.object(lc, "CORPUS_SHA256", lc.sha(raw)):
        return lc.Corpus(path)


class CaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.corpus = fixtures(Path(tmp.name) / "corpus")
        self.render = lc.Renderer(self.corpus, Codec())

    def test_all_families_fit_and_are_paired(self):
        for family in lc.FAMILIES:
            for depth in lc.DEPTHS:
                with self.subTest(family=family, depth=depth):
                    if family.endswith(("_before", "_after")) and not 4 <= depth + (
                            lc.SIDE_GAP if family.endswith("_after") else -lc.SIDE_GAP) <= 96:
                        with self.assertRaisesRegex(ValueError, "no room"):
                            lc.scenario(lc.Case(family, 42, depth), {})
                        continue
                    en = lc.Case(family, 42, depth)
                    es = lc.Case(family, 42, depth, "es")
                    a = self.render.prepare(en, 16384)
                    b = self.render.prepare(es, 16384)
                    self.assertEqual(a.meta["expected"], b.meta["expected"])
                    self.assertEqual(a.meta, self.render.prepare(en, 16384).meta)
                    self.assertNotEqual(a.messages, b.messages)
                    for item in (a, b):
                        self.assertTrue(0 <= 15872 - len(item.tokens) < 15872 * 0.005)
                        self.assertTrue(all(abs(p["target"] - p["percent"]) < 1 for p in item.meta["evidence"]))
                        self.assertEqual({s[0].split("/")[0] for s in item.meta["sources"]}, {"code", "bench", "docs"})
                        self.assertIn(depth, [p["target"] for p in item.meta["evidence"]])
                        if family.startswith("multi"):
                            self.assertEqual(len(item.meta["expected"]), int(family[5:]))
        self.assertFalse(set(self.corpus.order("pilot", "a")) & set(self.corpus.order("eval", "a")))
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.render.prepare(lc.Case("lookup", 1, 25), 1048576)

    def test_mutation_and_shared_history(self):
        def draw(i, turn=0):
            return self.render.prepare(lc.Case("agents", 77, 50, "es", i, turn, shared=True), 8192)
        a, b, changed = draw(0), draw(1), draw(0, 1)
        self.assertEqual(a.messages[:-1], b.messages[:-1])
        self.assertEqual(a.messages[:-1], changed.messages[:-1])
        self.assertGreater(lc.common_tokens(a.tokens, b.tokens), 7400)
        self.assertNotEqual(a.meta["expected"]["receipt"], changed.meta["expected"]["receipt"])
        self.assertNotIn(b.meta["expected"]["receipt"], lc.canonical(a.messages))
        self.assertNotEqual(lc.scenario(lc.Case("lookup", 1, 25), {})[-1],
                            lc.scenario(lc.Case("lookup", 2, 25), {})[-1])
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            lc._position([1, 2, 3, 1, 2], [1, 2])

    def test_distractor_control_changes_only_ticket_initials(self):
        for family, n in (("lookup", 2), ("absent", 3)):
            for d in lc.DEPTHS:
                a, b = [self.render.prepare(lc.Case(f, 1111, d), 16384)
                        for f in (family, family+"_distinct")]
                for key in ("expected", "sources", "evidence", "prompt_n"):
                    self.assertEqual(a.meta[key], b.meta[key])
                diffs = [(x, y) for x, y in zip(a.tokens, b.tokens, strict=True) if x != y]
                self.assertEqual(len(diffs), n)
                self.assertTrue(all(x == ord("T") and chr(y) in "XYR" for x, y in diffs))
                self.assertNotEqual(a.meta["case_id"], b.meta["case_id"])

    def test_grade_not_fooled_by_keys_fences_or_extra_values(self):
        expected = {"a": "x", "b": "y"}
        body = lc.canonical(expected)
        self.assertTrue(lc.grade(body, expected)["strict"])
        trailing = lc.grade(body + " extra", expected)
        self.assertFalse(trailing["strict"])
        self.assertFalse(trailing["content"])
        fence = chr(96) * 3
        marked = lc.grade(fence + "json\n" + body + "\n" + fence, expected)
        self.assertTrue(marked["content"])
        self.assertFalse(marked["strict"])
        self.assertFalse(lc.grade('{"a":"y","b":"x"}', expected)["content"])
        self.assertFalse(lc.grade('{"a":"z","a":"x","b":"y"}', expected)["strict"])
        self.assertFalse(lc.grade(body, expected, ["X"])["strict"])
        self.assertAlmostEqual(lc.grade('{"a":"x"}', expected)["f1"], 2 / 3)
        self.assertFalse(lc.grade('{"a":"x","b":"y","c":"z"}', expected)["content"])

    def test_exact_edit_boundaries_and_handoff(self):
        for index in (8191, 8192, 8193):
            pair = [self.render.prepare(lc.Case("edit", 38, 52, turn=i), 16384, boundary=index)
                    for i in range(2)]
            self.assertEqual(lc.common_tokens(pair[0].tokens, pair[1].tokens), index)
            self.assertNotEqual(pair[0].meta["expected"], pair[1].meta["expected"])
        cases = [self.render.prepare(lc.Case("handoff", 44, 50, session=i, shared=True), 16384)
                 for i in range(8)]
        for i, item in enumerate(cases):
            self.assertEqual(item.messages[:-1], cases[0].messages[:-1])
            self.assertEqual(item.meta["expected"]["next_build"], cases[(i+1) % 8].meta["expected"]["build"])

    def test_diagnosis_keeps_prose_separate_from_factual_fields(self):
        for i, name in enumerate(("disk_mib", "park_mib", "requested")):
            case = lc.Case("diagnose", 60+i, 5)
            prompt = self.render.prepare(case, 8192)
            expected = prompt.meta["expected"]
            docs = prompt.messages[1]["content"]
            self.assertIn(f'[REF {expected["code"]}]\n{name} code', docs)
            self.assertIn(f'[REF {expected["manual"]}]\n{name} docs', docs)
            if name == "requested":
                quantity = int(re.search(r"(\d+) clients", docs)[1])
            else:
                quantity = int(re.search(r"(\d+) inactive", docs)[1]) * int(re.search(r"(\d+) MiB", docs)[1])
            self.assertEqual(expected["value"], str(quantity))
            for value in (None, {}, "", "  ", 42):
                result = lc.grade(lc.canonical(dict(expected, explanation=value)), expected, explain=True)
                self.assertFalse(result["strict"] or result["content"])
                self.assertEqual(result["f1"], 1)
            self.assertFalse(lc.grade(lc.canonical(expected), expected, explain=True)["strict"])
            body = lc.canonical(dict(expected, explanation="For blind review."))
            self.assertTrue(lc.grade(body, expected, explain=True)["strict"])
            self.assertFalse(lc.grade(body, expected)["strict"])
            self.assertFalse(lc.grade(body, dict(expected, value="wrong"), explain=True)["content"])

    def test_alignment_cycle(self):
        render = self.render._render

        def skipped_token(case, window, reserve, shift, offset):
            item = render(case, window, reserve, shift, offset)
            if offset == 0 and case.turn == 1:
                # The token immediately before the mark merges with the mark.
                item.meta["evidence"][0]["token"] = 8192 if shift >= 0 else 8190
            return item

        with patch.object(self.render, "_render", skipped_token):
            a, b = [self.render.prepare(lc.Case("edit", 38, 52, turn=i), 16384, boundary=8191)
                    for i in range(2)]
        self.assertEqual([x.meta["alignment_offset"] for x in (a, b)], [1, 1])
        self.assertEqual(lc.common_tokens(a.tokens, b.tokens), 8191)

    def test_bad_pair_and_budget_are_rejected(self):
        case = lc.Case("edit", 38, 52)
        with self.assertRaisesRegex(ValueError, "budget"):
            self.render.prepare(case, 512, boundary=30)
        with self.assertRaisesRegex(ValueError, "two-turn"):
            self.render.prepare(lc.replace(case, turn=2), 16384, boundary=8191)
        with self.assertRaisesRegex(ValueError, "could not align"):
            with patch.object(lc, "common_tokens", return_value=0):
                self.render.prepare(case, 16384, boundary=8191)
        for args in (dict(turn=True), dict(session=1.5), dict(shared=1)):
            with self.assertRaisesRegex(ValueError, "types"):
                lc.replace(case, **args)

    def test_offline_tree_ignores_checkout_and_replacements(self):
        with tempfile.TemporaryDirectory() as temp:
            def git(*args, data=b""):
                return subprocess.check_output(["git", "-C", temp, *args], input=data).strip()

            git("init", "--quiet")
            original = git("hash-object", "-w", "--stdin", data=b"published")
            other = git("hash-object", "-w", "--stdin", data=b"local")
            tree = git("mktree", data=b"100644 blob " + original + "\tseñal.md\n".encode())
            git("replace", original, other)
            (Path(temp) / "señal.md").write_text("uncommitted", encoding="utf-8")
            rows = list(lc._tree(temp, tree.decode(), ("señal",), (".md",)))
            self.assertEqual(list(lc._files(temp, rows)), [("señal.md", original.decode(), b"published")])

    def test_corpus_identity_and_framing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "corpus"
            sample = fixtures(path)
            with self.assertRaisesRegex(ValueError, "digest"):
                lc.Corpus(path)
            with patch.object(lc, "CORPUS_SHA256", sample.digest):
                path.write_bytes(path.read_bytes() + b"\n")
                with self.assertRaisesRegex(ValueError, "digest"):
                    lc.Corpus(path)
        [(start, end, text)] = lc._excerpts("a" * 160 + "\n[REF 99]\n<|tool_call|>\n" + "b" * 2050)
        self.assertEqual((start, end), (1, 4))
        self.assertNotIn("[REF", text)
        self.assertNotIn("<|", text)
        self.assertTrue(text.endswith("[omitted]"))

    def test_oracles_and_diagnostic_types(self):
        def draw(family):
            result = self.render.prepare(lc.Case(family, 42, 25), 8192)
            return result.messages[1]["content"], result.meta["expected"]

        body, answer = draw("revision")
        self.assertIn("revision 3 / Approved / key=" + answer["key"], body)
        self.assertRegex(body, rf'\[REF {answer["override"]}\]\n.*CANCEL revision 4 only')
        self.assertEqual(draw("absent")[1], {"key": "UNKNOWN"})
        body, answer = draw("join")
        reserved = int(re.search(rf'selected cluster={answer["cluster"]} / reserved=(\d+)', body)[1])
        total = int(re.search(rf'inventory / cluster={answer["cluster"]} / total=(\d+)', body)[1])
        self.assertEqual(answer["free"], str(total - reserved))
        for kind in ("manual", "code"):
            body, answer = draw(kind)
            self.assertIn(f'[REF {answer["source"]}]', body)
            self.assertIn(f'approved exception / {answer["variable"]}={answer["applied"]}', body)
        result = lc.grade('{"qty":42}', {"qty": "42"})
        self.assertFalse(result["strict"])
        self.assertTrue(result["content"])


if __name__ == "__main__":
    unittest.main()
