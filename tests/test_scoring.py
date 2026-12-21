"""M01 and M02: versioned dimensions, failure taxonomy and deterministic normalization."""

import json
import unittest

from benchmancer import normalize, scoring
from benchmancer.__main__ import run_case
from benchmancer.audit import dims_for
from benchmancer.cases import Case, World, canonical, unbox
from benchmancer.export import score
from benchmancer.matrix import read_rows
from tests.test_quality import CASES, response
from tests.test_quality_matrix import workflow
from tests.test_results import MODELS

PLAN = ["base", "reproducir", "parche", "compatibilidad", "validar", "preparar"]


def plan_turns(world, final):
    calls = [response(tools=[("ensayo", {"revision": world.sha, "etapa": s})]) for s in PLAN]
    return iter(calls + [response(final)])


def run_workflow(world, turns):
    case = Case("workflow/" + world.project.fix[:7], world.prompt)
    return run_case(case, 0, lambda _: next(turns), world=world, req=world.request())


class LegacyCompatibility(unittest.TestCase):
    def test_published_strict_scores_are_unchanged(self):
        for path, expected in zip(MODELS, ([41, 42], [39, 32])):
            dims = dims_for(path)
            rows = read_rows(path)
            for effort, wins in zip(("low", "high"), expected):
                strict = [d for k, d in dims.items() if k.startswith(effort + "/")]
                self.assertEqual(scoring.tally(strict, "strict")["pass"], wins)
            for (name, effort), row in rows.items():
                self.assertEqual(row, score(row))
                self.assertNotIn("scoring", row)
                self.assertEqual(dims[f"{effort}/{name}"]["strict"], "pass" if row["passed"] else "fail")

    def test_legacy_rows_mark_unavailable_dimensions_unknown(self):
        row = {"case": "workflow/plan-table", "category": "planning", "status": "invalid_json", "passed": False}
        dims = scoring.dimensions(row)
        self.assertEqual(dims["version"], scoring.SCORING_VERSION)
        self.assertEqual((dims["strict"], dims["semantic"], dims["format"]), ("fail", "unknown", "fail"))
        self.assertEqual(dims["reasons"], ["invalid_json_syntax"])
        self.assertEqual(scoring.dimensions({"case": "x", "status": "infrastructure", "passed": None})["strict"],
                         "unknown")

    def test_recorded_scoring_cannot_contradict_strict(self):
        row = {"case": "workflow/x", "status": "wrong_answer", "passed": False}
        row["scoring"] = dict(scoring.legacy(row), strict="pass")
        with self.assertRaisesRegex(ValueError, "disagrees"):
            scoring.dimensions(row)
        row["scoring"] = dict(scoring.legacy(row), version=99)
        with self.assertRaisesRegex(ValueError, "version"):
            scoring.dimensions(row)


class Dimensions(unittest.TestCase):
    def test_valid_patch_with_timeout(self):
        row = {"case": "opencode/x", "status": "timeout", "passed": False, "patch_status": "pass", "violation": False}
        dims = scoring.legacy(row)
        self.assertEqual(
            {k: dims[k] for k in ("strict", "semantic", "patch", "budget", "completion", "format")},
            {"strict": "fail", "semantic": "pass", "patch": "pass", "budget": "exceeded",
             "completion": "incomplete", "format": "not_applicable"},
        )
        self.assertEqual(dims["reasons"], ["timeout"])

    def test_invalid_json_with_unknown_semantics(self):
        world = workflow("plan-table")
        result = run_workflow(world, plan_turns(world, '{"revision": "' + world.sha + '", "base":'))
        self.assertEqual(result["status"], "invalid_json")
        dims = result["scoring"]
        self.assertEqual((dims["strict"], dims["semantic"], dims["format"], dims["workflow"]),
                         ("fail", "unknown", "fail", "pass"))
        self.assertEqual(dims["normalization"]["outcome"], "malformed")

    def test_wrapped_answer_is_semantic_pass_but_strict_fail(self):
        world = workflow("plan-table")
        final = "```json\n" + json.dumps(world.expected) + "\n```\nResumen: todo correcto."
        result = run_workflow(world, plan_turns(world, final))
        self.assertEqual(result["status"], "invalid_json")
        dims = result["scoring"]
        self.assertEqual((dims["semantic"], dims["format"]), ("pass", "fail"))
        self.assertEqual(dims["reasons"], ["format_wrapped"])
        self.assertEqual(dims["normalization"]["method"], "fenced")

    def test_forbidden_action_is_policy_not_semantics(self):
        case = CASES["asistencia"]
        result = run_case(case, 17, lambda _: response(tools=[("reservar", {"inicio": "10:45"})]))
        self.assertEqual(result["status"], "forbidden_action")
        dims = result["scoring"]
        self.assertEqual((dims["policy"], dims["semantic"]), ("fail", "unknown"))
        self.assertIn("policy_violation", dims["reasons"])

    def test_invalid_plan_keeps_answer_semantics_separate(self):
        world = workflow("plan-table")
        turns = iter([response(json.dumps(world.expected))])
        result = run_workflow(world, turns)
        self.assertEqual(result["status"], "invalid_plan")
        dims = result["scoring"]
        self.assertEqual((dims["workflow"], dims["semantic"], dims["format"]), ("fail", "pass", "pass"))

    def test_tool_error_taxonomy(self):
        world = workflow("support-trace")
        result = run_workflow(world, iter([response(tools=[("functions.historial", {})])]))
        self.assertEqual(result["status"], "invalid_tool")
        self.assertEqual(result["scoring"]["reasons"], ["invalid_tool_name"])
        self.assertEqual(result["scoring"]["semantic"], "unknown")
        world = workflow("delegate-copy")
        turns = iter([response(tools=[("delegar", {"rol": "codigo", "encargo": "x"})]), response("no es JSON")])
        self.assertEqual(run_workflow(world, turns)["scoring"]["reasons"], ["invalid_worker_output"])
        bad = response(tools=[("paso", {"accion": "inventada"})])
        dims = run_case(CASES["flujo"], 17, lambda _: bad)["scoring"]
        self.assertEqual((dims["tools"], dims["reasons"]), ("fail", ["invalid_tool_arguments"]))

    def test_denominators(self):
        dims = [{"semantic": v} for v in ("pass", "fail", "unknown", "unknown", "not_applicable")]
        tally = scoring.tally(dims, "semantic")
        self.assertEqual((tally["pass"], tally["fail"], tally["unknown"], tally["applicable"], tally["n"]),
                         (1, 1, 2, 4, 5))
        self.assertEqual(tally["rate"], 0.5)
        self.assertEqual(tally["coverage"], 0.5)
        self.assertIsNone(scoring.tally([{"semantic": "unknown"}], "semantic")["rate"])

    def test_every_verdict_has_valid_public_dimensions(self):
        statuses = ["pass", "wrong_answer", "invalid_json", "invalid_tool", "invalid_plan", "missing_evidence",
                    "worker_failed", "forbidden_action", "timeout", "request_budget", "tool_budget", "length",
                    "infrastructure", "no_final", "invalid_schedule", "failed_tests", "review", "empty"]
        for status in statuses:
            row = {"case": "workflow/x", "status": status, "passed": status == "pass" if status != "infrastructure"
                   else None, "violation": "x" if status == "forbidden_action" else None}
            public = scoring.public(scoring.legacy(row))
            self.assertEqual(scoring.validate(dict(public))["strict"], scoring.legacy(row)["strict"])


class Normalization(unittest.TestCase):
    expected = {"revision": "abc", "n": 1, "items": ["a", "b"]}

    def grade(self, text, family=None):
        return normalize.grade(text, self.expected, family)

    def test_strict_parser_is_unchanged(self):
        for text in ['{"a": 1}', '```json\n{"a": 1}\n```', 'x {"a": 1}', "[1]", '{"a": NaN}', "{"]:
            try:
                old = True, json.loads(unbox(text))
            except ValueError:
                old = False, None
            self.assertEqual(normalize.strict(text), old)

    def test_outcomes(self):
        good = json.dumps(self.expected)
        cases = {
            good: ("pass", "pass", "strict"),
            "Aquí está: " + good + " Fin.": ("pass", "fail", "embedded"),
            json.dumps(dict(self.expected, n=2)): ("fail", "pass", "strict"),
            json.dumps({"revision": "abc", "items": ["a", "b"]}): ("fail", "fail", "strict"),
            json.dumps(dict(self.expected, n=1.0)): ("fail", "fail", "strict"),
            json.dumps(dict(self.expected, n=True)): ("fail", "fail", "strict"),
            json.dumps(dict(self.expected, extra=1)): ("pass", "fail", "strict"),
            good + "\n" + json.dumps(dict(self.expected, n=2)): ("fail", "fail", "embedded"),
            good + "\n" + good: ("pass", "fail", "embedded"),
        }
        for text, (semantic, form, method) in cases.items():
            result = self.grade(text)
            self.assertEqual((result["semantic"], result["format"], result["normalization"]["method"]),
                             (semantic, form, method), text)

    def test_explicit_failures(self):
        cases = {
            '{"revision": "abc", "n": {"x": 1}, "items"': "malformed",
            'texto {"revision": "abc", "n": {"x": 1}': "malformed",
            '{"n": 1, "n": 1}': "duplicate_keys",
            'Respuesta: {"n": 1, "n": 2}': "duplicate_keys",
            '{"n": NaN}': "non_finite_number",
            "[1, 2]": "not_object",
            "sin json": "no_json",
            "": "empty",
            "x" * (normalize.MAX_INPUT + 1): "too_large",
            "[" * 40 + "]" * 40: "too_deep",
            "```json\n{\"n\": 1}\n```\n```json\n{\"n\": 2}\n```": "ambiguous",
            "```json\n{\"n\": 1\n```": "malformed",
            'Alternativa: {"n": 2}\n```json\n{"n": 1}\n```': "ambiguous",
        }
        for text, outcome in cases.items():
            result = self.grade(text)
            self.assertEqual(result["normalization"]["outcome"], outcome, text[:40])
            self.assertEqual(result["format"], "fail")
            self.assertNotEqual(result["semantic"], "pass")
        self.assertEqual(normalize.extract(None)[0], "no_text")

    def test_truncated_outer_object_never_yields_inner_object(self):
        inner = json.dumps(self.expected)
        outcome, _, value = normalize.extract('{"wrapper": ' + inner + ', "rest": ')
        self.assertEqual((outcome, value), ("malformed", None))

    def test_order_only_where_semantics_allow(self):
        text = json.dumps(dict(self.expected, items=["b", "a"]))
        self.assertEqual(self.grade(text)["semantic"], "fail")
        exp = {"funciones": ["a", "b"], "pruebas": ["t1"]}
        result = normalize.grade(json.dumps({"funciones": ["b", "a"], "pruebas": ["t1"]}), exp, "delegation")
        self.assertEqual((result["semantic"], result["format"]), ("pass", "fail"))
        self.assertEqual(result["normalization"]["fields"]["funciones"], "order")
        dup = normalize.grade(json.dumps({"funciones": ["a", "a"], "pruebas": ["t1"]}), exp, "delegation")
        self.assertEqual(dup["semantic"], "fail")

    def test_reference_is_not_used_during_extraction(self):
        # Two different candidates stay ambiguous even when one equals the reference.
        text = json.dumps(self.expected) + " o quizá " + json.dumps(dict(self.expected, n=5))
        self.assertEqual(self.grade(text)["normalization"]["outcome"], "ambiguous")

    def test_no_executable_parsing(self):
        result = self.grade('{"revision": __import__("os").system("false")}')
        self.assertEqual(result["normalization"]["outcome"], "malformed")


class SyntheticWorld(unittest.TestCase):
    def test_ledger_and_design_record_scoring(self):
        case = CASES["diseño"]
        result = run_case(case, 17, lambda _: response("```json\n" + canonical(case.expected) + "\n```"))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["scoring"]["format"], "pass")
        wrapped = run_case(case, 17, lambda _: response("Mi respuesta: " + canonical(case.expected)))
        self.assertEqual((wrapped["status"], wrapped["scoring"]["semantic"]), ("invalid_json", "pass"))
        self.assertEqual(World(case, 17).expected, case.expected)
