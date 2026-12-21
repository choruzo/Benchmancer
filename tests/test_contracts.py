"""M06: structured output and tool-calling reliability suite, fully offline."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from benchmancer import contracts, schema
from benchmancer.contracts import FIXTURES, grade, label
from benchmancer.suites import Backend, Infrastructure, Rejected, read_rows, write_rows

DECLARED = {"json_schema": "declared", "tools": "declared", "tool_choice": "declared"}
# Pinned protocol: changing any v1 fixture, request or oracle input must bump contracts.VERSION.
PINNED = "296af053fe257363b403836dfe7b9af7a5d1174fdbebb1a0b10f7af9fcd1abfc"


def message(content=None, calls=()):
    return {"content": content, "tool_calls": [
        {"id": str(n), "type": "function", "function": {"name": name, "arguments": args}}
        for n, (name, args) in enumerate(calls)]}


def reply(msg, finish="stop"):
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}}


def set_path(value, path, new):
    target = value
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = new


def mutate(value):
    """A different value of the same JSON type."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    if isinstance(value, list):
        return value[:-1] if value else ["x"]
    return value + "x"


class SchemaValidator(unittest.TestCase):
    def test_types_follow_json_schema(self):
        self.assertEqual(schema.errors(True, {"type": "integer"}), [("$", "type")])
        self.assertEqual(schema.errors(2.0, {"type": "integer"}), [])
        self.assertEqual(schema.errors(1, {"type": "boolean"}), [("$", "type")])
        self.assertEqual(schema.errors(None, {"type": ["string", "null"]}), [])
        self.assertEqual(schema.errors(True, {"const": 1}), [("$", "const")])

    def test_objects_and_arrays(self):
        spec = {"type": "object", "properties": {"a": {"type": "array", "uniqueItems": True, "items": {"type": "string"}}},
                "required": ["a"], "additionalProperties": False}
        self.assertEqual(schema.errors({"a": ["x", "x"], "b": 1}, spec),
                         [("$.a", "uniqueItems"), ("$.b", "additionalProperties")])
        self.assertEqual(schema.errors({}, spec), [("$.a", "required")])

    def test_unknown_keywords_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported"):
            schema.check_schema({"type": "string", "format": "email"})
        with self.assertRaisesRegex(ValueError, "undeclared"):
            schema.check_schema({"type": "object", "properties": {}, "required": ["x"]})


class Fixtures(unittest.TestCase):
    def test_inventory(self):
        self.assertGreaterEqual(len(FIXTURES), 20)
        self.assertEqual(contracts.check(), [])
        categories = {f.category for f in FIXTURES}
        self.assertLessEqual({"nested", "enum", "types", "arrays", "optional", "closed", "unicode", "tool_args",
                              "control"}, categories)
        self.assertEqual(len({f.id for f in FIXTURES}), len(FIXTURES))

    def test_suite_is_pinned(self):
        self.assertEqual((contracts.VERSION, contracts.suite_digest()), (1, PINNED))
        self.assertEqual(contracts.SUITE_SHA256, PINNED)

    def test_prompt_and_native_schema_share_the_text(self):
        for fixture in FIXTURES:
            plain = contracts.request_for(fixture, "prompt")
            native = contracts.request_for(fixture, "schema")
            self.assertEqual(plain["messages"], native["messages"])
            self.assertNotIn("response_format", plain)
            self.assertEqual(native["response_format"]["json_schema"]["schema"], fixture.schema)
            tool = contracts.request_for(fixture, "tool", DECLARED)
            self.assertEqual(tool["tools"][0]["function"]["parameters"], fixture.schema)
            self.assertEqual(tool["tool_choice"]["function"]["name"], fixture.tool)
            no_choice = contracts.request_for(fixture, "tool", dict(DECLARED, tool_choice="rejected"))
            self.assertNotIn("tool_choice", no_choice)

    def test_free_prompt_does_not_leak_the_answers(self):
        for fixture in FIXTURES:
            text = contracts.instruction(fixture, "free")
            self.assertNotIn("{", text.split("Menciona")[-1])
            self.assertNotIn("Esquema", text)


class Oracles(unittest.TestCase):
    def test_reference_passes_every_constrained_mode(self):
        for fixture in FIXTURES:
            text = json.dumps(fixture.expected, ensure_ascii=False)
            for mode in ("prompt", "schema"):
                self.assertEqual(grade(fixture, mode, message(text))["outcome"], "pass", fixture.id)
            self.assertEqual(grade(fixture, "tool", message(calls=[(fixture.tool, text)]))["outcome"], "pass")

    def test_value_errors_are_semantic_not_schema(self):
        for fixture in FIXTURES:
            path, value = next((p, v) for p, v in fixture.facts if v is not None)
            answer = copy.deepcopy(fixture.expected)
            set_path(answer, path, mutate(value))
            graded = grade(fixture, "prompt", message(json.dumps(answer)))
            self.assertEqual(graded["semantic"], "fail", fixture.id)
            self.assertEqual(graded["syntax"], "pass")
            self.assertIn(graded["diagnostics"]["facts"][label(path)], ("mismatch", "missing"))

    def test_representation_errors_are_schema_not_semantic(self):
        checked = 0
        for fixture in FIXTURES:
            for path, value in fixture.facts:
                if type(value) is int:
                    answer = copy.deepcopy(fixture.expected)
                    set_path(answer, path, str(value))
                    graded = grade(fixture, "prompt", message(json.dumps(answer)))
                    self.assertEqual((graded["schema"], graded["semantic"], graded["outcome"]),
                                     ("fail", "pass", "schema_failure"), fixture.id)
                    checked += 1
                    break
        self.assertGreaterEqual(checked, 10)

    def test_extra_and_missing_keys(self):
        fixture = next(f for f in FIXTURES if f.id == "c13-mensaje")
        extra = dict(fixture.expected, cliente="4411")
        graded = grade(fixture, "prompt", message(json.dumps(extra)))
        self.assertEqual((graded["schema"], graded["semantic"]), ("fail", "pass"))
        self.assertIn("$.cliente:additionalProperties", graded["diagnostics"]["schema_errors"])
        missing = {k: v for k, v in fixture.expected.items() if k != "fecha"}
        graded = grade(fixture, "prompt", message(json.dumps(missing)))
        self.assertEqual((graded["schema"], graded["semantic"]), ("fail", "fail"))

    def test_optional_field_null_is_schema_failure_only(self):
        fixture = next(f for f in FIXTURES if f.id == "c11-proveedor")
        graded = grade(fixture, "prompt", message(json.dumps(dict(fixture.expected, web=None))))
        self.assertEqual((graded["schema"], graded["semantic"]), ("fail", "pass"))
        graded = grade(fixture, "prompt", message(json.dumps(dict(fixture.expected, web="https://x.es"))))
        self.assertEqual(graded["semantic"], "fail")

    def test_unordered_lists_only_where_declared(self):
        fixture = next(f for f in FIXTURES if f.id == "c14-despliegue")
        swapped = dict(fixture.expected, aprobadores=["Rubén", "Ana"])
        self.assertEqual(grade(fixture, "prompt", message(json.dumps(swapped)))["outcome"], "pass")
        fixture = next(f for f in FIXTURES if f.id == "c08-etiquetas")
        swapped = {"etiquetas": ["backend", "api", "pagos", "urgente"]}
        self.assertEqual(grade(fixture, "prompt", message(json.dumps(swapped)))["semantic"], "fail")

    def test_exact_strings_keep_escapes(self):
        fixture = next(f for f in FIXTURES if f.id == "c15-escapes")
        flattened = dict(fixture.expected, comentario=fixture.expected["comentario"].replace("\n\t", " "))
        self.assertEqual(grade(fixture, "prompt", message(json.dumps(flattened)))["semantic"], "fail")
        unicode = next(f for f in FIXTURES if f.id == "c16-sedes")
        stripped = {"sedes": ["Nandu Logistica", "Zurich Sud", "東京オフィス", "Café ☕ Norte"]}
        self.assertEqual(grade(unicode, "prompt", message(json.dumps(stripped)))["semantic"], "fail")
        escaped = json.dumps(unicode.expected)  # \\u escapes are valid JSON for the same strings
        self.assertEqual(grade(unicode, "prompt", message(escaped))["outcome"], "pass")


class StrictSyntax(unittest.TestCase):
    def test_no_hidden_repair(self):
        fixture = FIXTURES[0]
        text = json.dumps(fixture.expected)
        for wrapped in ("```json\n" + text + "\n```", "Aquí está: " + text, text + "\nListo."):
            graded = grade(fixture, "prompt", message(wrapped))
            self.assertEqual((graded["outcome"], graded["syntax"], graded["schema"], graded["semantic"]),
                             ("invalid_json", "fail", "unknown", "unknown"))
            self.assertTrue(graded["diagnostics"]["recoverable"])
        graded = grade(fixture, "prompt", message(text[:-5]), finish="length")
        self.assertEqual(graded["outcome"], "invalid_json")
        self.assertFalse(graded["diagnostics"]["recoverable"])
        self.assertIn("output_length", graded["reasons"])

    def test_non_object_json_is_a_schema_failure(self):
        graded = grade(FIXTURES[0], "schema", message("[]"))
        self.assertEqual((graded["syntax"], graded["schema"], graded["outcome"]), ("pass", "fail", "schema_failure"))


class ToolCalls(unittest.TestCase):
    def test_invocation_failures_are_distinct(self):
        fixture = next(f for f in FIXTURES if f.id == "c18-evento")
        good = json.dumps(fixture.expected)
        cases = {
            "no_call": message(good),
            "wrong_tool": message(calls=[("entregar", good)]),
            "multiple_calls": message(calls=[(fixture.tool, good), (fixture.tool, good)]),
        }
        for reason, msg in cases.items():
            graded = grade(fixture, "tool", msg)
            self.assertEqual((graded["outcome"], graded["reasons"]), ("tool_invocation_failure", [reason]))
            self.assertEqual(graded["semantic"], "unknown")
        graded = grade(fixture, "tool", message(calls=[(fixture.tool, good[:-1])]))
        self.assertEqual(graded["outcome"], "invalid_json")
        decoded = message(calls=[(fixture.tool, "{}")])
        decoded["tool_calls"][0]["function"]["arguments"] = fixture.expected
        self.assertEqual(grade(fixture, "tool", decoded)["outcome"], "pass")


class FreeText(unittest.TestCase):
    def test_presence_oracle(self):
        fixture = next(f for f in FIXTURES if f.id == "c02-pedido")
        text = ("El pedido P-2291 tiene A-100 (3 uds, 250 céntimos), B-220 (1 ud, 1990 céntimos) y C-031 "
                "(2 uds, 75 céntimos). Total: 2.890 céntimos.")
        self.assertEqual(grade(fixture, "free", message(text))["outcome"], "pass")
        self.assertEqual(grade(fixture, "free", message(text.replace("2.890", "2.880")))["semantic"], "fail")
        employee = next(f for f in FIXTURES if f.id == "c07-empleado")
        findings = grade(employee, "free", message("E-17 sigue activo y en remoto."))["diagnostics"]["facts"]
        self.assertEqual(findings["$.activo"], "not_assessable")
        self.assertEqual(findings["$.id"], "match")


class Runner(unittest.TestCase):
    def fake(self, handler):
        calls = []

        def transport(path, payload):
            calls.append(payload)
            return handler(payload)
        return Backend(None, "m", {"temperature": 0}, transport=transport), calls

    def test_unsupported_features_are_not_called_or_penalised(self):
        def handler(payload):
            raise AssertionError("must not call the backend")
        backend, _ = self.fake(handler)
        caps = {"json_schema": "not_declared", "tools": "not_declared", "tool_choice": "not_declared"}
        rows = list(contracts.run(backend, caps, ("schema", "tool"), FIXTURES[:2]))
        self.assertEqual({r["outcome"] for r in rows}, {"unsupported"})
        self.assertEqual({r["semantic"] for r in rows}, {"not_applicable"})

    def test_rejected_request_and_infrastructure(self):
        def rejected(payload):
            raise Rejected("HTTP 400: response_format")
        backend, _ = self.fake(rejected)
        row = contracts.attempt(FIXTURES[0], "schema", backend, DECLARED)
        self.assertEqual((row["outcome"], row["reasons"]), ("unsupported", ["backend_rejected"]))

        def down(payload):
            raise Infrastructure("connection refused")
        backend, _ = self.fake(down)
        self.assertEqual(contracts.attempt(FIXTURES[0], "prompt", backend, DECLARED)["outcome"], "infrastructure")

    def test_probe_records_capabilities(self):
        def handler(payload):
            if "response_format" in payload:
                raise Rejected("HTTP 400")
            return reply(message("{}"))
        backend, _ = self.fake(handler)
        self.assertEqual(contracts.probe(backend),
                         {"json_schema": "rejected", "tools": "accepted", "tool_choice": "accepted"})

    def test_run_records_settings_and_report(self):
        def handler(payload):
            fixture = next(f for f in FIXTURES if f.task in payload["messages"][0]["content"])
            if "tools" in payload:
                return reply(message(calls=[(fixture.tool, json.dumps(fixture.expected))]))
            if "response_format" in payload:
                return reply(message(json.dumps(fixture.expected)))
            if "lenguaje natural" in payload["messages"][0]["content"]:
                return reply(message("No lo sé."))
            return reply(message("```json\n" + json.dumps(fixture.expected) + "\n```"))
        backend, calls = self.fake(handler)
        rows = list(contracts.run(backend, DECLARED, contracts.MODES, FIXTURES[:4]))
        self.assertEqual(len(rows), 16)
        self.assertEqual({r["mode"] for r in rows[:4]}, set(contracts.MODES))
        self.assertEqual([r["mode"] for r in rows[4:8]][0], "schema")  # rotated order
        self.assertTrue(all(r["settings"] == {"temperature": 0} and r["capabilities"] == DECLARED for r in rows))
        outcomes = {r["mode"]: r["outcome"] for r in rows}
        self.assertEqual(outcomes, {"prompt": "invalid_json", "schema": "pass", "tool": "pass",
                                    "free": "semantic_failure"})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.jsonl"
            list(write_rows(path, rows))
            with self.assertRaises(FileExistsError):
                list(write_rows(path, rows))
            loaded = read_rows(path, "contracts")
        text = contracts.report(loaded)
        self.assertIn("| schema | 4 | 4/4 (100%) | 4/4 (100%) | 4/4 (100%) | 4/4 (100%) | 0 | 0 |", text)
        self.assertIn("| prompt | 4 | 0/4 (0%) |", text)
        self.assertNotIn("raw", contracts.public(rows[0]))
        self.assertIn("raw", rows[0])

    def test_fixture_digest_depends_on_mode_and_settings(self):
        f = FIXTURES[0]
        a = contracts.fixture_sha256(f, "prompt", {"temperature": 0}, DECLARED)
        self.assertEqual(a, contracts.fixture_sha256(f, "prompt", {"temperature": 0}, DECLARED))
        self.assertNotEqual(a, contracts.fixture_sha256(f, "schema", {"temperature": 0}, DECLARED))
        self.assertNotEqual(a, contracts.fixture_sha256(f, "prompt", {"temperature": 1}, DECLARED))


if __name__ == "__main__":
    unittest.main()


class CodexRegressions(unittest.TestCase):
    """Findings of the Codex review on #19."""

    def test_appended_objects_are_semantic_failures(self):
        for name, path in (("c02-pedido", ("pedido", "lineas")), ("c18-evento", ("asistentes",)),
                           ("c20-programar", ("servicios",)), ("c03-servicio", ("servicio", "entorno"))):
            fixture = next(f for f in FIXTURES if f.id == name)
            answer = copy.deepcopy(fixture.expected)
            target = lookup_path(answer, path)
            target.append(copy.deepcopy(target[0]))
            graded = grade(fixture, "prompt", message(json.dumps(answer)))
            self.assertEqual(graded["semantic"], "fail", name)
            self.assertEqual(graded["diagnostics"]["facts"][label(path) + ".length"], "mismatch")
        matrix = next(f for f in FIXTURES if f.id == "c09-ocupacion")
        answer = copy.deepcopy(matrix.expected)
        answer["matriz"][0].append(1)
        self.assertEqual(grade(matrix, "prompt", message(json.dumps(answer)))["semantic"], "fail")

    def test_strict_needs_an_assessed_syntax(self):
        fixture = FIXTURES[0]
        decoded = message(calls=[(fixture.tool, "{}")])
        decoded["tool_calls"][0]["function"]["arguments"] = fixture.expected
        row = dict(grade(fixture, "tool", decoded), mode="tool", fixture=fixture.id, category=fixture.category)
        self.assertEqual(row["outcome"], "pass")
        self.assertEqual(contracts.summary([row])["tool"]["strict"], (0, 1))


def lookup_path(value, path):
    for part in path:
        value = value[part]
    return value


class ReviewRegressions(unittest.TestCase):
    """Findings of the independent review of M06."""

    def fixture(self, name):
        return next(f for f in FIXTURES if f.id == name)

    def test_malformed_server_responses_are_infrastructure(self):
        for broken in ({"choices": ["x"]}, {"choices": [{"message": "hola"}]}, {"choices": [{"finish_reason": "stop"}]},
                       {"choices": [{"message": {"content": None, "tool_calls": 5}}]},
                       {"choices": [{"message": {"content": 5}}]}, {}):
            backend = Backend(None, "m", {}, transport=lambda path, payload, b=broken: b)
            row = contracts.attempt(FIXTURES[0], "prompt", backend, DECLARED)
            self.assertEqual(row["outcome"], "infrastructure", broken)
        odd = reply(message(calls=[]))
        odd["choices"][0]["message"]["tool_calls"] = [{"function": "x"}, "y"]
        odd["usage"] = "x"
        backend = Backend(None, "m", {}, transport=lambda path, payload: odd)
        row = contracts.attempt(FIXTURES[0], "tool", backend, DECLARED)
        self.assertEqual((row["outcome"], row["reasons"], row["usage"]), ("tool_invocation_failure", ["multiple_calls"], {}))

    def test_exact_strings_keep_trailing_characters(self):
        fixture = self.fixture("c19-archivo")
        trailing = dict(fixture.expected, contenido=fixture.expected["contenido"] + "\n")
        self.assertEqual(grade(fixture, "prompt", message(json.dumps(trailing)))["semantic"], "fail")

    def test_required_null_must_be_present(self):
        fixture = self.fixture("c12-reserva")
        missing = {k: v for k, v in fixture.expected.items() if k != "salida"}
        graded = grade(fixture, "prompt", message(json.dumps(missing)))
        self.assertEqual(graded["diagnostics"]["facts"]["$.salida"], "missing")
        self.assertEqual(graded["semantic"], "fail")

    def test_patterns_follow_json_schema_regex(self):
        fixture = self.fixture("c17-factura")
        newline = dict(fixture.expected, emision="2027-02-03\n")
        self.assertEqual(grade(fixture, "prompt", message(json.dumps(newline)))["schema"], "fail")
        self.assertEqual(schema.errors("٦١٢٣٤٥٦٧٨", {"type": "string", "pattern": r"^\d{9}$"}), [("$", "pattern")])
        with self.assertRaisesRegex(ValueError, "character class"):
            schema.check_schema({"type": "string", "pattern": "[a$]"})

    def test_free_oracle_does_not_credit_absence(self):
        fixture = self.fixture("c10-copias")
        findings = grade(fixture, "free", message("Hubo una incidencia a las 11:00; copias: 3."))["diagnostics"]["facts"]
        self.assertEqual(findings["$.incidencias"], "not_assessable")
        self.assertEqual(grade(fixture, "free", message("No hubo incidencias y se hicieron tres copias."))["outcome"],
                         "pass")

    def test_free_oracle_ignores_accents(self):
        fixture = self.fixture("c04-tickets")
        text = "T1: Crítica. T2: Media. T3: Alta. T4: Baja."
        self.assertEqual(grade(fixture, "free", message(text))["outcome"], "pass")

    def test_report_separates_configurations_and_rejects_duplicates(self):
        def handler(payload):
            fixture = next(f for f in FIXTURES if f.task in payload["messages"][0]["content"])
            return reply(message(json.dumps(fixture.expected)))
        rows = []
        for name in ("a", "b"):
            backend = Backend(None, name, {"temperature": 0}, transport=lambda path, payload: handler(payload))
            rows += list(contracts.run(backend, DECLARED, ("prompt",), FIXTURES[:2]))
        text = contracts.report(rows)
        self.assertIn("## a", text)
        self.assertIn("## b", text)
        self.assertEqual(text.count("| prompt | 2 | 2/2 (100%) |"), 2)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            contracts.report(rows + rows[:1])

    def test_dimensions_use_their_own_denominators(self):
        rows = [dict(r, model="m", settings={}, capabilities=DECLARED, fixture=f"f{n}", category="control")
                for n, r in enumerate([grade(FIXTURES[0], "prompt", message("no es JSON")),
                                       grade(FIXTURES[0], "prompt", message(json.dumps(FIXTURES[0].expected)))])]
        rows = [dict(r, mode="prompt") for r in rows]
        table = contracts.summary(rows)["prompt"]
        self.assertEqual((table["syntax"], table["schema"], table["semantic"], table["strict"]),
                         ((1, 2), (1, 1), (1, 1), (1, 2)))

    def test_tool_mode_without_tool_choice_is_reported_apart(self):
        caps = dict(DECLARED, tool_choice="rejected")
        backend = Backend(None, "m", {}, transport=lambda path, payload: reply(message("texto")))
        row = contracts.attempt(FIXTURES[0], "tool", backend, caps)
        self.assertFalse(row["forced"])
        self.assertIn("| tool (sin tool_choice) |", contracts.report([row]))
        self.assertTrue(contracts.attempt(FIXTURES[0], "tool", backend, DECLARED)["forced"])

    def test_probe_infrastructure_failure_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run.jsonl"
            code = contracts.main(["run", "--url", "http://127.0.0.1:9", "--model", "m", "--probe", "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertFalse(out.exists())

    def test_server_decoded_arguments_get_no_syntax_credit(self):
        fixture = FIXTURES[0]
        decoded = message(calls=[(fixture.tool, "{}")])
        decoded["tool_calls"][0]["function"]["arguments"] = fixture.expected
        graded = grade(fixture, "tool", decoded)
        self.assertEqual((graded["syntax"], graded["schema"], graded["semantic"], graded["outcome"]),
                         ("not_applicable", "pass", "pass", "pass"))
        self.assertTrue(graded["diagnostics"]["server_decoded_arguments"])
        listed = message(calls=[(fixture.tool, "{}")])
        listed["tool_calls"][0]["function"]["arguments"] = [1]
        self.assertEqual(grade(fixture, "tool", listed)["outcome"], "invalid_json")
