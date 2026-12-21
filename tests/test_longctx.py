"""M09: long-context and instruction-following suite, offline."""

import json
import re
import unittest

from benchmancer import longctx as L
from benchmancer.longctx import BY_ID, FIXTURES, grade, make
from benchmancer.suites import Backend

PINNED = "b6572af02860db4614fa605856fbe54a53b2938e4eac958140cae82c70ea3fee"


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
            # Facts do not depend on length or depth.
            self.assertEqual(es.expected | {"fuente": None}, make(fixture, "es", 200, 0.1).expected | {"fuente": None})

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
        missing = {k: v for k, v in source.expected.items() if k != "fuente"}
        self.assertEqual(grade(source, json.dumps(missing))["category"], "format")
        self.assertEqual(grade(source, self.answer(source, fuente="D-00000"))["category"], "retrieval")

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
        variants = list(L.plan({4096: {"es": 30, "en": 30}}, fixtures=FIXTURES[:3]))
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
        self.assertIn("| 4096 | 30 | 1000–1000 | tokenize_messages | 9 | 9/9 (100%) |", text)
        self.assertNotIn("raw", L.public(rows[0]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            L.report(rows + rows[:1])


if __name__ == "__main__":
    unittest.main()
