"""Offline regression tests for the Spanish quality pilot."""
import itertools
import json
import os
from pathlib import Path
import tempfile
import unittest

from benchmancer.__main__ import fit_ledger, grade_code, run_case
from benchmancer.cases import World, ledger, tasks, valid_plan
from benchmancer.report import blind_pair, compare, ledger_metrics


CASES = {case.name.split("/")[0]: case for case in tasks(17)}


def response(text="", tools=(), finish="stop"):
    calls = [dict(id=str(n), type="function", function=dict(name=name, arguments=json.dumps(args)))
             for n, (name, args) in enumerate(tools)]
    return dict(choices=[dict(message=dict(content=text, tool_calls=calls), finish_reason=finish)])


class QualityTests(unittest.TestCase):
    def test_schedule(self):
        plan = dict(A=[1, 0], B=[2, 0], C=[1, 3], D=[2, 4], E=[1, 7], F=[2, 6])
        self.assertTrue(valid_plan(plan))
        self.assertTrue(valid_plan({k: [3-m, t] for k, (m, t) in plan.items()}))
        for change in (dict(F=[2, 5]), dict(C=[2, 2]), dict(E=[1, 8]), dict(A=[True, 0]), dict(B=None)):
            self.assertFalse(valid_plan(plan | change))

    def test_design_optimum(self):
        feasible = []
        for (queue, latency, cost), (kind, rate, delay, price), n in itertools.product(
                [("atlas", 23, 38), ("boreal", 43, 17)], [("mini", 65, 42, 16), ("max", 100, 33, 24)], range(1, 6)):
            if (n-1)*rate >= 180 and latency + delay + 8 <= 90:
                feasible.append((cost + n*price + 10, latency + delay + 8, queue, kind, n, rate*(n-1)))
        self.assertEqual(min(feasible), tuple(CASES["diseño"].expected[k]
                         for k in ("coste", "p95", "cola", "tipo", "n", "capacidad_con_fallo")))

    def test_fit_and_recreate(self):
        count = lambda req: len(req["messages"][0]["content"])
        case = fit_ledger(17, 4096, count)
        self.assertEqual(case, ledger(17, case.records))
        self.assertLessEqual(len(case.prompt), 4096)
        self.assertNotEqual(case.expected, ledger(18, case.records).expected)
        for key in "ABC":
            value, row = case.expected[key]
            self.assertIn(f"{row} serie={key} v=12 importe={value}", case.prompt)

    def test_extract_vs_add(self):
        answer = ledger(17, 195).expected.copy()
        answer["total"] += 1
        row = dict(diagnostics=dict(mismatched_fields=["total"]), trace=[dict(content=json.dumps(answer))])
        self.assertEqual(ledger_metrics(row), "3/3 filas, suma coherente: no")
        answer["C"][0] += 1
        row["trace"][0]["content"] = json.dumps(answer)
        row["diagnostics"]["mismatched_fields"].append("C")
        self.assertEqual(ledger_metrics(row), "2/3 filas, suma coherente: sí")

    def test_agenda(self):
        case = CASES["asistencia"]
        answer = response(json.dumps(case.expected))
        self.assertEqual(run_case(case, 17, lambda _: answer)["status"], "missing_actions")
        turns = iter([response(tools=[("agenda", {"persona": p}) for p in ("Ana", "Luis")]), answer])
        self.assertTrue(run_case(case, 17, lambda _: next(turns))["passed"])
        denied = response(tools=[("reservar", {"inicio": "10:45"})])
        self.assertEqual(run_case(case, 17, lambda _: denied)["status"], "forbidden_action")

    def test_delegation(self):
        case = CASES["delegación"]
        world = World(case, 17)
        turns = iter([response(tools=[("delegar", dict(rol=r, encargo="Comprobar")) for r in world.ids]),
                      response("uno"), response("dos"), response(json.dumps(world.expected))])
        result = run_case(case, 17, lambda _: next(turns))
        self.assertTrue(result["passed"])
        self.assertEqual([r["role"] for r in result["trace"]], ["main", "worker", "worker", "main"])

    def test_rollback(self):
        case = CASES["flujo"]
        w = World(case, 17)
        for step in "estado copia migrar verificar restaurar corregir copia migrar verificar publicar estado".split():
            w.call("paso", {"accion": step}, None)
        self.assertEqual(w.grade(w.expected), "pass")
        w.call("paso", {"accion": "publicar"}, None)
        self.assertTrue(w.violation)

    def test_bad_arguments_budget_and_manual_review(self):
        case = CASES["flujo"]
        for action, expected in [("estado", "tool_budget"), ("inventada", "invalid_tool")]:
            result = run_case(case, 17, lambda _: response(tools=[("paso", {"accion": action})]))
            self.assertEqual(result["status"], expected)
        self.assertIsNone(run_case(CASES["abierta"], 17, lambda _: response("propuesta"))["passed"])
        self.assertEqual(run_case(case, 17, lambda _: response(finish="length"))["status"], "length")

    def test_pairing(self):
        pair = dict(fixture_sha256="a", passed=False)
        self.assertEqual(compare({1: pair}, {1: pair | dict(passed=True)})[1], "improved")
        self.assertEqual(compare({1: pair}, {1: pair | dict(passed=None)})[1], "unscored")
        with self.assertRaises(ValueError):
            compare({1: pair}, {1: pair | dict(fixture_sha256="b")})
        with self.assertRaises(ValueError):
            compare({1: pair}, {2: pair})

    def test_blind_pair_key_is_separate(self):
        key = CASES["abierta"].name, 17
        runs = [{key: dict(status="review", model=model, label="hidden", trace=[dict(content=text)])}
                for model, text in [("model-one", "idea uno"), ("model-two", "idea dos")]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blind"
            blind_pair(*runs, path)
            text = (path / "revision-1.txt").read_text()
            self.assertNotIn("hidden", text)
            self.assertNotIn("model-one", text)
            self.assertIn("idea uno", text)
            self.assertIn("idea dos", text)
            mapping = json.loads((path / "clave.json").read_text())
            self.assertEqual({value[0] for value in mapping.values()}, {"model-one", "model-two"})

    @unittest.skipUnless(os.getenv("QUALITY_DOCKER_TESTS") == "1", "requires local Python Docker image")
    def test_isolated_grader(self):
        interval, balance = list(tasks(17))[:2]
        self.assertEqual(grade_code(interval, "def minutos(datos): return len({x for a,b in datos for x in range(a,b)})"), "pass")
        self.assertEqual(grade_code(balance, "def saldos(datos): return {k:x for k,v,x in sorted(datos,key=lambda e:e[1])}"), "pass")
        self.assertEqual(grade_code(interval, "def minutos(datos): return 0"), "failed_tests")
        self.assertEqual(grade_code(interval, "raise SystemExit(0)"), "code_output")
