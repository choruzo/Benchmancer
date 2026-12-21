"""M09: long-context and instruction-following suite, offline."""

import json
import tempfile
from pathlib import Path
import re
import unittest

from benchmancer import longctx as L
from benchmancer.longctx import BY_ID, FIXTURES, grade, make
from benchmancer.suites import Backend

PINNED = "bc145469af914dd754ecda11451a704da96d07c562c228e8f2b6ac97481e29b8"


def text_of(variant):
    return "\n".join(m["content"] for m in variant.messages)


def appears(value, text):
    if isinstance(value, list):
        return all(appears(v, text) for v in value)
    return re.search(r"(?<![\w-])" + re.escape(str(value)) + r"(?![\w-])", text) is not None


def length_counter(payload):
    return sum(len(m["content"]) for m in payload["messages"]) // 4


class Fixtures(unittest.TestCase):
    def test_inventory(self):
        self.assertGreaterEqual(len(FIXTURES), 20)
        kinds = {f.kind for f in FIXTURES}
        self.assertEqual(kinds, {"retrieval", "distractor", "revision", "aggregation", "arithmetic", "instruction"})
        self.assertEqual(L.suite_digest(), PINNED)

    def test_seeded_and_language_matched(self):
        for fixture in FIXTURES:
            es, en = make(fixture, "es", 60, 0.5), make(fixture, "en", 60, 0.5)
            self.assertEqual(es.expected, en.expected, fixture.id)
            self.assertEqual(es.positions, en.positions)
            self.assertEqual(es.messages, make(fixture, "es", 60, 0.5).messages)
            self.assertNotEqual(es.expected, make(fixture, "es", 60, 0.5, seed=18).expected, fixture.id)
            # Facts, source ids included, do not depend on length or depth.
            self.assertEqual(es.expected, make(fixture, "es", 200, 0.1).expected)

    def test_no_leakage_and_unique_evidence(self):
        for fixture in FIXTURES:
            for lang in L.LANGS:
                variant = make(fixture, lang, 120, 0.5)
                prompt = text_of(variant)
                question = variant.messages[-1]["content"].rsplit("\n\n", 1)[-1]
                needles = [line for line in prompt.split("\n") if any(i in line for i in variant.needle_ids)]
                for key in variant.derived:
                    value = variant.expected[key]
                    # Small numbers occur in filler dates, and a choice among named options is in the question.
                    if not (isinstance(value, int) and value < 100) and not appears(value, question):
                        self.assertFalse(appears(value, prompt), (fixture.id, key, value))
                for key in variant.keys:
                    if key in variant.derived:
                        continue
                    value = variant.expected[key]
                    if isinstance(value, str) and fixture.kind != "instruction":
                        self.assertTrue(appears(value, "\n".join(needles)), (fixture.id, key))
                        fill = "\n".join(l for l in prompt.split("\n") if l not in needles)
                        self.assertFalse(appears(value, fill.replace(question, "")), (fixture.id, key))

    def test_depth_sweep_moves_only_the_key_needle(self):
        fixture = BY_ID["l01-codigo"]
        for depth in L.DEPTHS:
            variant = make(fixture, "es", 100, depth)
            docs = variant.messages[-1]["content"].split("\n\n")[1].split("\n")
            index = next(i for i, d in enumerate(docs) if variant.needle_ids[0] in d)
            self.assertEqual(index, round(depth * 100))
        self.assertEqual(make(BY_ID["l11-suma"], "es", 100, 0.1).depth, "spread")

    def test_multi_turn_structure(self):
        override = make(BY_ID["l22-cambio"], "es", 30, 0.5)
        self.assertEqual([m["role"] for m in override.messages], ["user", "assistant", "user", "assistant", "user"])
        self.assertIn("mayúsculas", override.messages[-1]["content"])
        self.assertEqual(override.expected["codigo"], override.expected["codigo"].upper())


class Grading(unittest.TestCase):
    def answer(self, variant, **change):
        return json.dumps(dict(variant.expected, **change), ensure_ascii=False)

    def test_reference_passes_everywhere(self):
        for fixture in FIXTURES:
            for lang in L.LANGS:
                variant = make(fixture, lang, 40, 0.9)
                self.assertEqual(grade(variant, self.answer(variant))["category"], "pass", fixture.id)

    def test_retrieval_versus_calculation(self):
        variant = make(BY_ID["l11-suma"], "es", 40)
        values = variant.expected["valores"]
        self.assertEqual(grade(variant, self.answer(variant, total=variant.expected["total"] + 1))["category"],
                         "calculation")
        self.assertEqual(grade(variant, self.answer(variant, valores=values[:-1] + [values[-1] + 1]))["category"],
                         "retrieval")
        percent = make(BY_ID["l16-porcentaje"], "en", 40)
        self.assertEqual(grade(percent, self.answer(percent, variacion_pct=999))["category"], "calculation")

    def test_distractor_and_revision_answers_are_retrieval_failures(self):
        similar = make(BY_ID["l05-similar"], "es", 40, 0.5)
        wrong = re.search(r"Norte es (\S+)\.", text_of(similar))[1]
        self.assertEqual(grade(similar, self.answer(similar, codigo=wrong))["category"], "retrieval")
        revision = make(BY_ID["l08-revision"], "es", 40)
        self.assertEqual(grade(revision, self.answer(revision, revision=2))["category"], "retrieval")

    def test_instruction_failures(self):
        lower = make(BY_ID["l19-minusculas"], "es", 40, 0.5)
        graded = grade(lower, self.answer(lower, codigo=lower.expected["codigo"].upper()))
        self.assertEqual(graded["category"], "instruction")
        upper = make(BY_ID["l22-cambio"], "es", 40, 0.5)
        self.assertEqual(grade(upper, self.answer(upper, codigo=upper.expected["codigo"].lower()))["category"],
                         "instruction")
        notes = make(BY_ID["l21-sin-notas"], "en", 40, 0.5)
        self.assertEqual(grade(notes, self.answer(notes, notas="x"))["category"], "instruction")
        source = make(BY_ID["l20-fuente"], "es", 40, 0.5)
        self.assertNotIn("fuente", source.keys)  # only the earlier instruction asks for it
        missing = {k: v for k, v in source.expected.items() if k != "fuente"}
        graded = grade(source, json.dumps(missing))
        self.assertEqual((graded["category"], graded["diagnostics"]["content"]), ("instruction", "pass"))
        self.assertEqual(grade(source, self.answer(source, fuente="D-00000"))["category"], "retrieval")
        bracketed = self.answer(source, fuente="[" + source.expected["fuente"] + "]")
        self.assertEqual(grade(source, bracketed)["category"], "pass")

    def test_format_is_strict_with_a_tolerant_diagnostic(self):
        variant = make(BY_ID["l01-codigo"], "es", 40, 0.5)
        graded = grade(variant, "La respuesta es ```json\n" + self.answer(variant) + "\n```")
        self.assertEqual(graded["category"], "format")
        self.assertEqual(graded["diagnostics"]["tolerant"]["category"], "pass")
        self.assertEqual(grade(variant, "", finish="length")["reasons"], ["output_length"])


class Accounting(unittest.TestCase):
    def test_calibration_is_monotonic_and_fits(self):
        small = L.calibrate(length_counter, "es", 4096, 1024)
        large = L.calibrate(length_counter, "es", 16384, 1024)
        self.assertLess(small, large)
        for fixture in FIXTURES:
            variant = make(fixture, "es", small, 0.5)
            self.assertLessEqual(length_counter({"messages": variant.messages}), 4096 - 1024 + 200, fixture.id)
        self.assertIsNone(L.calibrate(length_counter, "es", 600, 512))

    def fake(self, reply, count=1000, limit=8192):
        def transport(path, payload):
            if path == "/props":
                return {"default_generation_settings": {"n_ctx": limit}}
            if path == "/tokenize":
                return {"count": count}
            return reply(payload)
        return Backend(None, "m", {"temperature": 0}, transport=transport)

    def test_unsupported_lengths_are_never_sent(self):
        backend = self.fake(lambda payload: self.fail("must not be sent"), count=7000)
        row = L.attempt(make(BY_ID["l01-codigo"], "es", 40, 0.5), backend, target=8192, max_context=8192,
                        context_source="props", reserve=2048)
        self.assertEqual((row["category"], row["prompt_tokens_counted"]), ("unsupported", 7000))

    def test_rejection_and_silent_truncation_are_context_limits(self):
        from benchmancer.suites import Rejected

        def too_long(payload):
            raise Rejected("HTTP 400: the request exceeds the available context size")
        row = L.attempt(make(BY_ID["l01-codigo"], "es", 40, 0.5), self.fake(too_long), target=4096,
                        max_context=None, context_source=None, reserve=512)
        self.assertEqual(row["category"], "context_limit")

        def truncated(payload):
            return {"choices": [{"message": {"content": "{\"codigo\": \"X\"}"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 5}}
        row = L.attempt(make(BY_ID["l01-codigo"], "es", 40, 0.5), self.fake(truncated, count=1000), target=4096,
                        max_context=8192, context_source="props", reserve=512)
        self.assertEqual((row["category"], row["reasons"]), ("context_limit", ["silent_truncation"]))

    def test_run_plan_and_report(self):
        variants = [(t, v) for t, _, _, _, v in L.plan({4096: {"es": 30, "en": 30}}, fixtures=FIXTURES[:3])]
        self.assertEqual(len(variants), 3 * 3 * 2)

        def answer(payload):
            content = payload["messages"][-1]["content"]
            variant = next(v for _, v in variants if v.messages[-1]["content"] == content)
            return {"choices": [{"message": {"content": json.dumps(variant.expected)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 9}}
        backend = self.fake(answer)
        rows = [L.attempt(v, backend, target=t, max_context=8192, context_source="props", reserve=1024)
                for t, v in variants]
        self.assertEqual({r["category"] for r in rows}, {"pass"})
        text = L.report(rows)
        self.assertIn("· es", text)
        self.assertIn("· en", text)
        self.assertIn("| 4096 | 30 | 1000–1000 | tokenize_messages | 0 | 9 | 9/9 (100%) |", text)
        self.assertNotIn("raw", L.public(rows[0]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            L.report(rows + rows[:1])


class CodexRegressions(unittest.TestCase):
    """Findings of the Codex review on #21."""

    def test_source_fixture_does_not_forbid_the_source(self):
        for lang in L.LANGS:
            variant = make(BY_ID["l20-fuente"], lang, 40, 0.5)
            final = variant.messages[-1]["content"]
            self.assertNotIn("exactamente", final)
            self.assertNotIn("exactly", final)
        plain = make(BY_ID["l01-codigo"], "es", 40, 0.5)
        self.assertIn("exactamente", plain.messages[-1]["content"])

    def test_unexpected_keys_fail_the_format(self):
        variant = make(BY_ID["l01-codigo"], "es", 40, 0.5)
        graded = grade(variant, json.dumps(dict(variant.expected, notas="extra")))
        self.assertEqual((graded["category"], graded["reasons"]), ("format", ["unexpected_keys"]))
        notes = make(BY_ID["l21-sin-notas"], "es", 40, 0.5)
        self.assertEqual(grade(notes, json.dumps(dict(notes.expected, notas="x")))["category"], "instruction")
        source = make(BY_ID["l20-fuente"], "es", 40, 0.5)
        self.assertEqual(grade(source, json.dumps(source.expected))["category"], "pass")

    def test_calibrate_defaults_skip_targets_without_room(self):
        calls = []

        def transport(path, payload):
            if path == "/tokenize":
                calls.append(1)
                return {"count": sum(len(m["content"]) for m in payload["messages"]) // 4}
            raise AssertionError(path)
        import benchmancer.suites as suites
        original = suites.Backend.post
        suites.Backend.post = lambda self, path, payload: transport(path, payload)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "units.json"
                self.assertEqual(L.main(["calibrate", "--url", "http://x", "--model", "m", "--out", str(out)]), 0)
                units = json.loads(out.read_text())["units"]
        finally:
            suites.Backend.post = original
        self.assertNotIn("4096", units)
        self.assertEqual(sorted(map(int, units)), [t for t in L.TARGETS if t > 4096])

    def test_rows_carry_the_suite_digest(self):
        variant = make(BY_ID["l01-codigo"], "es", 40, 0.5)

        def transport(path, payload):
            if path == "/tokenize":
                return {"count": 100}
            return {"choices": [{"message": {"content": json.dumps(variant.expected)}, "finish_reason": "stop"}]}
        row = L.attempt(variant, Backend(None, "m", {}, transport=transport), target=4096, max_context=8192,
                        context_source="props", reserve=512)
        self.assertEqual(L.public(row)["suite_sha256"], L.SUITE_SHA256)
        self.assertEqual(L.SUITE_SHA256, PINNED)


class ReviewRegressions(unittest.TestCase):
    """Findings of the independent review of M09."""

    def test_targets_without_a_fit_are_reported_unsupported(self):
        with self.assertRaisesRegex(ValueError, "no room"):
            L.calibrate(length_counter, "es", 4096, 4096)
        planned = list(L.plan({4096: {"es": None, "en": 30}}, fixtures=FIXTURES[:1], depths=(0.5,)))
        self.assertEqual([(lang, v is None) for _, lang, _, _, v in planned], [("es", True), ("en", False)])
        backend = Backend(None, "m", {}, transport=lambda *a: self.fail("never sent"))
        row = L.unsupported(FIXTURES[0], "es", 4096, 0.5, backend, max_context=8192, context_source="props",
                            reserve=4096)
        self.assertEqual((row["category"], row["reasons"]), ("unsupported", ["calibration_no_fit"]))
        self.assertIn("| 4096 | — |", L.report([row]))

    def test_estimate_guards_servers_without_a_tokenizer(self):
        from benchmancer.suites import Rejected

        def transport(path, payload):
            if path in ("/tokenize", "/apply-template"):
                raise Rejected("HTTP 404")
            self.fail("an oversized prompt must not be sent")
        variant = make(BY_ID["l01-codigo"], "es", 400, 0.5)
        row = L.attempt(variant, Backend(None, "m", {}, transport=transport), target=4096, max_context=2048,
                        context_source="declared", reserve=512)
        self.assertEqual((row["category"], row["count_method"]), ("unsupported", "estimated"))

    def test_percentages_never_fall_on_a_half(self):
        for seed in range(2000):
            built = L.b_percent(L.random.Random(f"{seed}:l16-porcentaje"), "es")
            before, after = built.expected["octubre"], built.expected["noviembre"]
            self.assertNotEqual((200 * (after - before)) % (2 * before), before, seed)

    def test_recorded_positions_are_actual_positions(self):
        for name in ("l05-similar", "l07-otro-ano", "l11-suma", "l08-revision"):
            for depth in (0.0, 0.5, 0.9, 1.0):
                variant = make(BY_ID[name], "es", 100, depth)
                docs = variant.messages[-1]["content"].split("\n\n")[1].split("\n")
                actual = [next(i for i, d in enumerate(docs) if d.startswith(f"[{nid}]")) for nid in variant.needle_ids]
                self.assertEqual(actual, variant.positions, (name, depth))
        key = make(BY_ID["l05-similar"], "es", 100, 0.9)
        self.assertEqual(key.positions[0], 90)

    def test_haystack_grows_monotonically(self):
        sizes = [length_counter({"messages": make(BY_ID["l01-codigo"], "es", n, 0.5).messages}) for n in range(20, 300)]
        self.assertEqual(sizes, sorted(sizes))
        short, long = make(BY_ID["l01-codigo"], "es", 50, 0.0), make(BY_ID["l01-codigo"], "es", 80, 0.0)
        self.assertTrue(long.messages[-1]["content"].split("\n\n")[1].startswith(
            short.messages[-1]["content"].split("\n\n")[1].rsplit("\n", 1)[0]))

    def test_only_overflow_messages_are_context_limits(self):
        self.assertTrue(L.OVERFLOW.search("the request exceeds the available context size, try increasing it"))
        self.assertTrue(L.OVERFLOW.search("This model's maximum context length is 8192 tokens"))
        self.assertFalse(L.OVERFLOW.search("max_tokens exceeds maximum allowed length"))
        self.assertFalse(L.OVERFLOW.search("unsupported parameter for context caching"))

    def test_truncation_is_reported_even_when_the_answer_passes(self):
        variant = make(BY_ID["l01-codigo"], "es", 40, 0.5)

        def transport(path, payload):
            if path == "/tokenize":
                return {"count": 1000}
            return {"choices": [{"message": {"content": json.dumps(variant.expected)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 5}}
        row = L.attempt(variant, Backend(None, "m", {}, transport=transport), target=4096, max_context=8192,
                        context_source="props", reserve=512)
        self.assertEqual((row["category"], row["truncated"]), ("pass", True))
        self.assertTrue(L.public(row)["truncated"])
        self.assertIn("| tokenize_messages | 1 |", L.report([row]))


if __name__ == "__main__":
    unittest.main()
