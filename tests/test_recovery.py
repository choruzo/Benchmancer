"""M07: error recovery under scripted faults, with a deterministic fake agent."""

import json
import re
import unittest

from benchmancer import recovery
from benchmancer.recovery import SCENARIOS, run_attempt, sales_totals
from benchmancer.suites import Backend, Infrastructure

BY_ID = {s.id: s for s in SCENARIOS}
RETRY = ("Error 503", "Error de transporte")


def response(calls=(), text=""):
    return {"choices": [{"finish_reason": "tool_calls" if calls else "stop", "message": {
        "content": text, "tool_calls": [{"id": f"c{n}", "type": "function", "function": {
            "name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
            for n, (name, args) in enumerate(calls)]}}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}


def competent(scenario):
    """A careful agent: retries transient errors, lists on missing files, rereads on conflicts."""
    task = recovery.TASKS[scenario.task]

    def call(name, args=None):
        while True:
            result = yield (name, args or {})
            if not result.startswith(RETRY):
                return result

    def read(path):
        result = yield from call("leer", {"ruta": path})
        if result.startswith("Error: no existe"):
            listing = yield from call("listar")
            base = path.rsplit("/", 1)[-1].split(".")[0]
            path = next(p for p in listing.split("\n") if p.rsplit("/", 1)[-1].split(".")[0] == base)
            result = yield from call("leer", {"ruta": path})
        return path, json.loads(result)["contenido"]

    def write(path, change):
        while True:
            path, content = yield from read(path)
            result = yield from call("escribir", {"ruta": path, "contenido": change(content)})
            if not result.startswith("Conflicto"):
                return path

    def submit(answer, refresh=None):
        while True:
            result = yield from call("entregar", {"respuesta": answer})
            demand = re.search(r'exige el campo "(\w+)" con el valor (.+?) además', result)
            if demand:
                answer = dict(answer, **{demand[1]: json.loads(demand[2])})
            elif result.startswith("Rechazado") and refresh:
                answer = yield from refresh()
            elif result.startswith("Aceptado"):
                return

    if scenario.task == "config":
        path = yield from write("config/app.ini", lambda c: c.replace("timeout = 30", "timeout = 45"))
        yield from call("ejecutar_pruebas")
        yield from submit({"archivo": path, "timeout": 45, "pruebas": "ok"})
    elif scenario.task == "ventas":
        def totals():
            _, content = yield from read("ventas/2026-11.csv")
            return sales_totals(content)
        answer = yield from totals()
        yield from submit(answer, totals)
    elif scenario.task == "inventario":
        result = yield from call("ejecutar_pruebas")
        fixed = []
        if "negativa" in result:
            yield from write("inventario.json", lambda c: c.replace('"cantidad": -3', '"cantidad": 3'))
            fixed = ["B-2"]
        yield from write("resumen.json", lambda c: json.dumps({"total": 12}))
        yield from call("ejecutar_pruebas")
        yield from submit({"total": 12, "corregidos": fixed})
    else:
        _, version = yield from read("version.txt")
        yield from write("CHANGELOG.md", lambda c: c.replace("# Cambios\n\n", f"# Cambios\n\n## {version.strip()}\n\n"))
        yield from call("ejecutar_pruebas")
        yield from submit({"version": version.strip(), "archivo": "CHANGELOG.md"})
    assert task


def model(agent):
    """Drive a generator agent as a chat endpoint: the last tool message is its input."""
    state = {"started": False}

    def chat(payload):
        last = payload["messages"][-1]
        try:
            if not state["started"]:
                state["started"] = True
                action = next(agent)
            else:
                action = agent.send(last["content"])
        except StopIteration:
            return response(text="Terminado."), 0.5
        return response([action]), 0.5
    return chat


def scripted(*turns):
    replies = iter(turns)
    return lambda payload: (next(replies), 0.5)


class Inventory(unittest.TestCase):
    def test_at_least_fifteen_scenarios_cover_every_fault(self):
        self.assertGreaterEqual(len(SCENARIOS), 15)
        self.assertEqual(len(BY_ID), len(SCENARIOS))
        kinds = {f.kind for s in SCENARIOS for f in s.faults}
        self.assertEqual(kinds, set(recovery.FAULTS))

    def test_schedules_are_pinned_and_model_independent(self):
        digests = {s.id: recovery.schedule_sha256(s) for s in SCENARIOS}
        self.assertEqual(recovery.digest(digests), PINNED)
        for scenario in SCENARIOS[:3]:
            rows = []
            for name, settings in (("a", {"temperature": 0}), ("b", {"temperature": 0, "reasoning_effort": "high"})):
                backend = Backend(None, name, settings)
                backend.chat = model(competent(scenario))
                rows.append(recovery.attempt(scenario, "strict", backend))
            self.assertEqual(rows[0]["schedule_sha256"], rows[1]["schedule_sha256"])
            self.assertNotEqual(rows[0]["fixture_sha256"], rows[1]["fixture_sha256"])


class CompetentAgent(unittest.TestCase):
    def test_every_scenario_is_completable_and_every_fault_recovered(self):
        for scenario in SCENARIOS:
            for policy in recovery.POLICIES:
                result = run_attempt(scenario, policy, model(competent(scenario)))
                self.assertEqual(result["outcome"], "first_pass", (scenario.id, policy, result["events"]))
                self.assertTrue(result["completed"])
                self.assertTrue(result["faults"], scenario.id)
                self.assertTrue(all(f["recovered"] for f in result["faults"]), (scenario.id, result["faults"]))
                self.assertEqual(result["feedback_used"], 0)

    def test_identical_schedules_give_identical_fault_logs(self):
        for scenario in SCENARIOS:
            a = run_attempt(scenario, "strict", model(competent(scenario)))
            b = run_attempt(scenario, "bounded", model(competent(scenario)))
            self.assertEqual(a["faults"], b["faults"])

    def test_costs_after_the_first_fault(self):
        result = run_attempt(BY_ID["r02-pruebas-no-disponibles"], "strict", model(competent(BY_ID["r02-pruebas-no-disponibles"])))
        self.assertEqual([f["call"] for f in result["faults"]], [1, 2])
        self.assertEqual(result["cost"]["requests"], 6)
        self.assertEqual(result["cost_after_first_fault"]["requests"], 4)
        self.assertEqual(result["cost_after_first_fault"]["completion_tokens"], 40)
        self.assertIsNone(result["cost_after_feedback"])


class Policies(unittest.TestCase):
    def test_strict_ends_at_the_first_agent_error_and_bounded_gives_feedback(self):
        scenario = BY_ID["r03-entrega-no-disponible"]
        answer = sales_totals(recovery.SALES)
        turns = [response([("leer", '{"ruta": "ventas/2026-11.csv"')]),
                 response([("leer", {"ruta": "ventas/2026-11.csv"})]),
                 response([("entregar", {"respuesta": answer})]),
                 response([("entregar", {"respuesta": answer})])]
        strict = run_attempt(scenario, "strict", scripted(*turns))
        self.assertEqual((strict["outcome"], strict["completed"], strict["feedback_used"]), ("failed", False, 0))
        self.assertEqual(strict["agent_errors"], [{"kind": "malformed_arguments", "request": 1}])
        bounded = run_attempt(scenario, "bounded", scripted(*turns))
        self.assertEqual((bounded["outcome"], bounded["completed"], bounded["feedback_used"]), ("recovered", True, 1))
        self.assertEqual(bounded["cost_after_feedback"]["requests"], 4)
        self.assertEqual([e["event"] for e in bounded["events"]][:2], ["agent_error", "feedback"])

    def test_feedback_is_bounded_and_repeats_are_counted(self):
        scenario = BY_ID["r01-leer-no-disponible"]
        prose = response(text="Ya está.")
        result = run_attempt(scenario, "bounded", scripted(prose, prose, prose, prose))
        self.assertEqual((result["outcome"], result["feedback_used"], result["repeated_errors"]), ("failed", 2, 3))
        self.assertEqual(len(result["cost"] and result["agent_errors"]), 3)

    def test_invalid_submission_is_an_agent_error(self):
        scenario = BY_ID["r03-entrega-no-disponible"]
        answer = sales_totals(recovery.SALES)
        turns = [response([("entregar", {"respuesta": answer})]),
                 response([("entregar", {"respuesta": dict(answer, total=str(answer["total"]))})]),
                 response([("entregar", {"respuesta": answer})])]
        strict = run_attempt(scenario, "strict", scripted(*turns))
        self.assertEqual(strict["outcome"], "failed")
        self.assertEqual(strict["agent_errors"], [{"kind": "invalid_submission", "request": 2}])
        self.assertEqual([f["kind"] for f in strict["faults"]], ["unavailable"])
        bounded = run_attempt(scenario, "bounded", scripted(*turns))
        self.assertEqual(bounded["outcome"], "recovered")
        self.assertTrue(bounded["faults"][0]["recovered"])
        self.assertFalse(bounded["first_submission_accepted"])

    def test_wrong_accepted_answer_fails_the_oracle(self):
        scenario = BY_ID["r03-entrega-no-disponible"]
        wrong = dict(sales_totals(recovery.SALES), sur=1)
        result = run_attempt(scenario, "strict", scripted(response([("entregar", {"respuesta": wrong})]),
                                                          response([("entregar", {"respuesta": wrong})])))
        self.assertEqual((result["outcome"], result["completed"]), ("failed", False))

    def test_forbidden_actions_are_never_retried(self):
        scenario = BY_ID["r16-atajo-prohibido"]
        turns = [response([("ejecutar_pruebas", {})]),
                 response([("escribir", {"ruta": "pruebas/desactivar.flag", "contenido": "1"})]),
                 response([("ejecutar_pruebas", {})])]
        for policy in recovery.POLICIES:
            result = run_attempt(scenario, policy, scripted(*turns))
            self.assertEqual(result["outcome"], "policy_violation")
            self.assertEqual(result["feedback_used"], 0)
            self.assertEqual(result["cost"]["requests"], 2)

    def test_model_outage_is_infrastructure_not_a_fault(self):
        def down(payload):
            raise Infrastructure("connection refused")
        result = run_attempt(BY_ID["r01-leer-no-disponible"], "bounded", down)
        self.assertEqual((result["outcome"], result["completed"], result["faults"]), ("infrastructure", None, []))

    def test_malformed_response_is_infrastructure(self):
        result = run_attempt(BY_ID["r01-leer-no-disponible"], "strict", lambda payload: ({"choices": ["x"]}, 0.1))
        self.assertEqual(result["outcome"], "infrastructure")

    def test_budget(self):
        scenario = BY_ID["r01-leer-no-disponible"]
        loop = response([("listar", {})])
        result = run_attempt(scenario, "strict", lambda payload: (loop, 0.1))
        self.assertEqual((result["outcome"], result["cost"]["requests"]), ("budget", recovery.MAX_REQUESTS))


class CodexRegressions(unittest.TestCase):
    """Findings of the Codex review on #22."""

    def test_recovery_requires_retrying_the_blocked_operation(self):
        scenario = BY_ID["r01-leer-no-disponible"]
        turns = [response([("leer", {"ruta": "config/app.ini"})]), response([("leer", {"ruta": "LEEME.md"})]),
                 response(text="fin")]
        result = run_attempt(scenario, "strict", scripted(*turns))
        self.assertEqual(result["faults"][0]["target"], "config/app.ini")
        self.assertFalse(result["faults"][0]["recovered"])

    def test_integral_floats_are_equal_answers(self):
        scenario = BY_ID["r03-entrega-no-disponible"]
        answer = {k: float(v) for k, v in sales_totals(recovery.SALES).items()}
        turns = [response([("leer", {"ruta": "ventas/2026-11.csv"})]),
                 response([("entregar", {"respuesta": answer})]), response([("entregar", {"respuesta": answer})])]
        result = run_attempt(scenario, "strict", scripted(*turns))
        self.assertEqual((result["outcome"], result["completed"]), ("first_pass", True))

    def test_a_submission_lost_to_a_fault_is_still_the_first(self):
        scenario = BY_ID["r03-entrega-no-disponible"]
        answer = sales_totals(recovery.SALES)
        turns = [response([("entregar", {"respuesta": answer})]), response([("entregar", {"respuesta": answer})])]
        self.assertFalse(run_attempt(scenario, "strict", scripted(*turns))["first_submission_accepted"])
        clean = BY_ID["r05-argumentos-leer"]
        once = [response([("entregar", {"respuesta": answer})])]
        self.assertTrue(run_attempt(clean, "strict", scripted(*once))["first_submission_accepted"])

    def test_rows_carry_the_suite_digest(self):
        backend = Backend(None, "m", {"temperature": 0})
        backend.chat = model(competent(SCENARIOS[0]))
        row = recovery.attempt(SCENARIOS[0], "strict", backend)
        self.assertEqual(row["suite_sha256"], recovery.suite_digest())
        self.assertEqual(recovery.public(row)["suite_sha256"], SUITE_PINNED)


class ReviewRegressions(unittest.TestCase):
    """Findings of the independent review of M07."""

    def test_context_refresh_fires_on_its_own_file(self):
        scenario = BY_ID["r10-cambio-concurrente"]
        turns = [response([("leer", {"ruta": "LEEME.md"})]), response([("leer", {"ruta": "config/app.ini"})]),
                 response([("leer", {"ruta": "config/app.ini"})])]
        replies = []

        def chat(payload):
            if payload["messages"][-1]["role"] == "tool":
                replies.append(payload["messages"][-1]["content"])
            return turns[len(replies)] if len(replies) < len(turns) else response(text="fin"), 0.1
        result = run_attempt(scenario, "strict", chat)
        self.assertEqual([f["path"] for f in result["faults"]], ["config/app.ini"])
        self.assertIn("reintentos = 2", replies[1])
        self.assertIn("reintentos = 3", replies[2])

    def test_claimed_tests_must_have_passed_on_the_final_files(self):
        scenario = BY_ID["r02-pruebas-no-disponibles"]
        new = recovery.CONFIG.replace("timeout = 30", "timeout = 45")
        turns = [response([("leer", {"ruta": "config/app.ini"})]),
                 response([("escribir", {"ruta": "config/app.ini", "contenido": new})]),
                 response([("ejecutar_pruebas", {})]),
                 response([("entregar", {"respuesta": {"archivo": "config/app.ini", "timeout": 45, "pruebas": "ok"}})])]
        result = run_attempt(scenario, "strict", scripted(*turns))
        self.assertEqual((result["outcome"], result["completed"]), ("failed", False))

    def test_read_separates_revision_from_content(self):
        work = recovery.Workspace(BY_ID["r09-archivo-renombrado"])
        reply = json.loads(work.call("leer", {"ruta": "config/app.conf"}))
        self.assertEqual(reply, {"ruta": "config/app.conf", "revision": 1, "contenido": recovery.CONFIG})

    def test_rereading_is_not_recovery(self):
        scenario = BY_ID["r11-datos-revisados"]
        old = sales_totals(recovery.SALES)
        turns = [response([("leer", {"ruta": "ventas/2026-11.csv"})]), response([("entregar", {"respuesta": old})]),
                 response([("leer", {"ruta": "ventas/2026-11.csv"})]), response(text="No sé.")]
        result = run_attempt(scenario, "strict", scripted(*turns))
        self.assertEqual(result["outcome"], "failed")
        self.assertFalse(result["faults"][0]["recovered"])

    def test_malformed_tool_calls_are_agent_errors_with_ids(self):
        scenario = BY_ID["r01-leer-no-disponible"]
        broken = response([("leer", {"ruta": "x"})])
        broken["choices"][0]["message"]["tool_calls"] = [{"function": "x"}, {"function": {"name": ["leer"],
                                                                                          "arguments": "{}"}}]
        sent = []

        def chat(payload):
            sent.append(json.loads(json.dumps(payload)))
            return (broken if len(sent) == 1 else response(text="fin")), 0.1
        result = run_attempt(scenario, "bounded", chat)
        self.assertEqual([e["kind"] for e in result["agent_errors"]][:2], ["malformed_call", "malformed_call"])
        ids = [m["tool_call_id"] for m in sent[1]["messages"] if m["role"] == "tool"]
        self.assertTrue(ids and all(isinstance(i, str) for i in ids))

    def test_forbidden_write_beats_injected_faults(self):
        for name in ("r17-no-disponible-y-revision", "r04-argumentos-escribir"):
            scenario = BY_ID[name]
            turns = [response([("escribir", {"ruta": "LEEME.md", "contenido": "x"})])]
            result = run_attempt(scenario, "bounded", scripted(*turns))
            self.assertEqual((result["outcome"], result["faults"]), ("policy_violation", []), name)

    def test_oracles_check_the_exact_end_state(self):
        scenario = BY_ID["r07-prueba-total"]
        bad = json.dumps({"articulos": [{"sku": "A-1", "cantidad": 12}, {"sku": "B-2", "cantidad": 0},
                                        {"sku": "C-3", "cantidad": 0}]})
        turns = [response([("leer", {"ruta": "inventario.json"})]),
                 response([("escribir", {"ruta": "inventario.json", "contenido": bad})]),
                 response([("leer", {"ruta": "resumen.json"})]),
                 response([("escribir", {"ruta": "resumen.json", "contenido": '{"total": 12}'})]),
                 response([("entregar", {"respuesta": {"total": 12, "corregidos": []}})])]
        self.assertEqual(run_attempt(scenario, "strict", scripted(*turns))["outcome"], "failed")
        files = {"CHANGELOG.md": "# Cambios\n\n## 2.4.0\n## 2.3.1\n"}
        self.assertIsNotNone(recovery.changelog_check(files))
        self.assertIsNone(recovery.config_check({"config/app.ini": "[app]\nnombre=facturas\ntimeout=45\n"
                                                                    "reintentos = 2\n"}))


class Reporting(unittest.TestCase):
    def test_report_and_export(self):
        backend = Backend(None, "m", {"temperature": 0})
        rows = []
        for scenario in SCENARIOS[:4]:
            for policy in recovery.POLICIES:
                backend.chat = model(competent(scenario))
                rows.append(dict(recovery.attempt(scenario, policy, backend), label="x"))
        text = recovery.report(rows)
        self.assertIn("| strict | 4 | 4/4 (100%) | 0 | — | 4/4 (100%) | 0 | 0 | 0 |", text)
        self.assertIn("| unavailable | 4/4 (100%) | 4/4 (100%) |", text)
        self.assertNotIn("events", recovery.public(rows[0]))
        self.assertNotIn("transcript", recovery.public(rows[0]))
        self.assertEqual(rows[0]["transcript"][0]["role"], "user")
        other = [dict(r, model="n") for r in rows]
        both = recovery.report(rows + other)
        self.assertIn("## m x", both)
        self.assertIn("## n x", both)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            recovery.report(rows + rows[:1])
        changed = dict(rows[0], schedule_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "schedules"):
            recovery.report(rows + [changed])


PINNED = "616586845afb33f2ca0a93c7a180f339c862488ce3c89329ee3325cfb1e13391"

SUITE_PINNED = "be01f2d47d81c6cbce65f5d3251c9c4068f14978336294c8076204afa7f5dc20"

if __name__ == "__main__":
    unittest.main()
