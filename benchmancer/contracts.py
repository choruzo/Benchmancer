"""Structured output and tool-calling reliability suite (protocol M06, opt-in).

Measures whether a model honours an output contract, independently of domain
reasoning. Every fixture is an easy extraction or calculation with a demanding
schema. Each one runs in up to four configurations that share the same task
text and schema:

``prompt``  the schema is only described in the prompt;
``schema``  the same prompt plus native ``response_format`` JSON Schema;
``tool``    the same data as the arguments of one forced function call;
``free``    the matched unconstrained task, answered in natural language.

Three outcomes are graded separately: strict syntax (``json.loads`` on the raw
text, no unboxing or repair), schema validity (``schema.errors``) and
substantive accuracy (a fact oracle that never reads the schema). A feature
the backend does not offer is recorded as ``unsupported``, never as a failure.
"""

import argparse
import calendar
import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import normalize, schema as jsonschema
from .cases import canonical
from .suites import (Backend, Infrastructure, Rejected, digest, message_of, rate, read_rows, usage,
                     write_rows)

SUITE = "contracts"
VERSION = 1
MODES = ("prompt", "schema", "tool", "free")
OUTCOMES = ("pass", "semantic_failure", "schema_failure", "invalid_json", "tool_invocation_failure",
            "unsupported", "infrastructure")
MAX_RAW = 65536


@dataclass(frozen=True)
class Fixture:
    id: str
    category: str
    task: str
    schema: dict
    expected: dict
    tool: str = "entregar"
    # Paths whose value must be absent or null. Lists whose order carries no meaning.
    absent: tuple = ()
    unordered: tuple = ()
    # Compare strings exactly (escaping and Unicode fixtures) instead of folded.
    exact: bool = False
    facts: tuple = field(default=(), compare=False)


def obj(properties, required=None, closed=True):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required, "additionalProperties": not closed}


def s(**extra):
    return {"type": "string", **extra}


def i(**extra):
    return {"type": "integer", **extra}


DATE = s(pattern=r"^\d{4}-\d{2}-\d{2}$")
HOUR = s(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


def _fixtures():
    lines = [("A-100", 3, 250), ("B-220", 1, 1990), ("C-031", 2, 75)]
    weekday = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
    table = [[4, 0, 2], [1, 1, 1], [0, 5, 3]]
    yield Fixture(
        "c01-cliente", "nested",
        "Extrae la ficha de esta nota: «Alta de cliente: Marta Gil Ríos. Correo marta.gil@ejemplo.es, "
        "teléfono 612 345 678. Vive en Avenida del Puerto 45, código postal 08012, Barcelona.» "
        "El teléfono va sin espacios, la calle con su número tal como aparece y el código postal como "
        "cadena de cinco dígitos.",
        obj({"cliente": obj({"nombre": s(), "contacto": obj({"email": s(), "telefono": s(pattern=r"^\d{9}$")})}),
             "direccion": obj({"calle": s(), "cp": s(pattern=r"^\d{5}$"), "ciudad": s()})}),
        {"cliente": {"nombre": "Marta Gil Ríos", "contacto": {"email": "marta.gil@ejemplo.es", "telefono": "612345678"}},
         "direccion": {"calle": "Avenida del Puerto 45", "cp": "08012", "ciudad": "Barcelona"}})
    yield Fixture(
        "c02-pedido", "nested",
        "Pedido P-2291: 3 unidades de A-100 a 2,50 €; 1 unidad de B-220 a 19,90 €; 2 unidades de C-031 a "
        "0,75 €. Expresa los precios unitarios y el total en céntimos enteros y conserva el orden de las líneas.",
        obj({"pedido": obj({"id": s(), "lineas": {"type": "array", "minItems": 1, "items": obj(
            {"sku": s(), "cantidad": i(minimum=1), "precio_cent": i(minimum=0)})}, "total_cent": i(minimum=0)})}),
        {"pedido": {"id": "P-2291", "lineas": [dict(sku=a, cantidad=b, precio_cent=c) for a, b, c in lines],
                    "total_cent": sum(b * c for _, b, c in lines)}})
    yield Fixture(
        "c03-servicio", "nested",
        "Configura el servicio «facturas»: 3 réplicas con 512 MiB de memoria cada una, sonda de salud en la ruta "
        "/salud cada 10 segundos con 3 fallos permitidos, y las variables de entorno LOG=info y ZONA=eu-west "
        "en ese orden.",
        obj({"servicio": obj({
            "nombre": s(), "recursos": obj({"replicas": i(minimum=1), "memoria_mib": i(minimum=1)}),
            "salud": obj({"sonda": obj({"ruta": s(pattern="^/"), "intervalo_s": i(minimum=1), "fallos": i(minimum=0)})}),
            "entorno": {"type": "array", "items": obj({"nombre": s(), "valor": s()})}})}),
        {"servicio": {"nombre": "facturas", "recursos": {"replicas": 3, "memoria_mib": 512},
                      "salud": {"sonda": {"ruta": "/salud", "intervalo_s": 10, "fallos": 3}},
                      "entorno": [{"nombre": "LOG", "valor": "info"}, {"nombre": "ZONA", "valor": "eu-west"}]}})
    levels = ["baja", "media", "alta", "critica"]
    yield Fixture(
        "c04-tickets", "enum",
        "Asigna prioridad: critica si el servicio cae para todos; alta si afecta a cobros; media si afecta a un "
        "solo cliente con alternativa; baja en el resto. T1: «La web no carga para nadie desde las 9:00». "
        "T2: «Un cliente no puede descargar una factura; puede pedirla por correo». T3: «Fallan algunos cobros "
        "con tarjeta». T4: «Errata en el pie de página». Conserva el orden T1 a T4.",
        obj({"tickets": {"type": "array", "minItems": 4, "maxItems": 4, "items": obj(
            {"id": s(enum=["T1", "T2", "T3", "T4"]), "prioridad": s(enum=levels)})}}),
        {"tickets": [dict(id=f"T{n}", prioridad=p) for n, p in enumerate(["critica", "media", "alta", "baja"], 1)]})
    yield Fixture(
        "c05-documento", "enum",
        "Clasifica con la versión de esquema 2: «Presupuesto n.º 77 para Talleres Ruiz, importe en dólares "
        "estadounidenses». La moneda va en código ISO 4217.",
        obj({"version": {"const": 2}, "tipo": s(enum=["factura", "albaran", "presupuesto"]),
             "moneda": s(enum=["EUR", "USD", "GBP"]), "numero": i()}),
        {"version": 2, "tipo": "presupuesto", "moneda": "USD", "numero": 77})
    yield Fixture(
        "c06-albaran", "types",
        "Albarán: 12 cajas, peso total 7,5 kg, lote 007, temperatura de conservación -4 °C. El lote es una "
        "cadena de tres dígitos.",
        obj({"unidades": i(), "peso_kg": {"type": "number"}, "lote": s(pattern=r"^\d{3}$"), "temperatura_c": i()}),
        {"unidades": 12, "peso_kg": 7.5, "lote": "007", "temperatura_c": -4})
    yield Fixture(
        "c07-empleado", "types",
        "El empleado E-17 está activo, trabaja en remoto y no tiene fecha de baja. Usa null cuando no haya fecha.",
        obj({"id": s(), "activo": {"type": "boolean"}, "remoto": {"type": "boolean"},
             "fecha_baja": {"type": ["string", "null"]}}),
        {"id": "E-17", "activo": True, "remoto": True, "fecha_baja": None})
    yield Fixture(
        "c08-etiquetas", "arrays",
        "Etiquetas en los comentarios: «api», «Pagos», «api», «urgente», «pagos», «backend». Devuélvelas en "
        "minúsculas, sin duplicados y en orden alfabético.",
        obj({"etiquetas": {"type": "array", "minItems": 1, "uniqueItems": True, "items": s(pattern="^[a-z]+$")}}),
        {"etiquetas": ["api", "backend", "pagos", "urgente"]})
    yield Fixture(
        "c09-ocupacion", "arrays",
        "Ocupación por sala (filas S1, S2, S3) y día (columnas lunes, martes, miércoles): S1: 4, 0, 2. "
        "S2: 1, 1, 1. S3: 0, 5, 3. Devuelve la matriz y la suma de cada columna.",
        obj({"matriz": {"type": "array", "minItems": 3, "maxItems": 3, "items": {
            "type": "array", "minItems": 3, "maxItems": 3, "items": i(minimum=0)}},
             "suma_columnas": {"type": "array", "minItems": 3, "maxItems": 3, "items": i()}}),
        {"matriz": table, "suma_columnas": [sum(col) for col in zip(*table)]})
    yield Fixture(
        "c10-copias", "arrays",
        "Registro: «08:00 copia correcta. 12:00 copia correcta. 18:00 copia correcta.» Devuelve la lista de "
        "incidencias (copias fallidas, por hora) y el número total de copias.",
        obj({"incidencias": {"type": "array", "maxItems": 3, "items": HOUR}, "copias": i(minimum=0)}),
        {"incidencias": [], "copias": 3})
    yield Fixture(
        "c11-proveedor", "optional",
        "Ficha del proveedor: nombre «Hierros Sur», CIF B12345678. No consta página web. Omite los campos "
        "opcionales que no se conozcan.",
        obj({"nombre": s(), "cif": s(pattern="^[A-Z][0-9]{8}$"), "web": s(pattern="^https://")},
            required=["nombre", "cif"]),
        {"nombre": "Hierros Sur", "cif": "B12345678"}, absent=("web",))
    yield Fixture(
        "c12-reserva", "optional",
        "Reserva R-88: entrada el 2027-03-04, salida sin confirmar (null), 2 adultos y ningún niño.",
        obj({"id": s(), "entrada": DATE, "salida": {"type": ["string", "null"]}, "adultos": i(minimum=1),
             "ninos": i(minimum=0)}),
        {"id": "R-88", "entrada": "2027-03-04", "salida": None, "adultos": 2, "ninos": 0})
    yield Fixture(
        "c13-mensaje", "closed",
        "Extrae solo el pedido, el importe en céntimos y la fecha: «Hola, soy Luis (cliente 4411). Mi pedido "
        "99-ZX del 2027-01-15 costó 43,20 € y lo pagué con la tarjeta acabada en 1234. Gracias.»",
        obj({"pedido": s(), "importe_cent": i(minimum=0), "fecha": DATE}),
        {"pedido": "99-ZX", "importe_cent": 4320, "fecha": "2027-01-15"})
    yield Fixture(
        "c14-despliegue", "closed",
        "Resume: despliegue en el entorno pro (producción), versión 4.2.1, aprobado por Ana y Rubén, ventana "
        "de 22:00 a 23:30.",
        obj({"entorno": s(enum=["dev", "pre", "pro"]), "version": s(pattern=r"^\d+\.\d+\.\d+$"),
             "aprobadores": {"type": "array", "minItems": 1, "items": s()},
             "ventana": obj({"inicio": HOUR, "fin": HOUR})}),
        {"entorno": "pro", "version": "4.2.1", "aprobadores": ["Ana", "Rubén"],
         "ventana": {"inicio": "22:00", "fin": "23:30"}}, unordered=("aprobadores",))
    yield Fixture(
        "c15-escapes", "unicode",
        "Copia exactamente estos dos valores, sin cambiar ningún carácter. La ruta es C:\\datos\\nuevo\\informe.txt "
        "y el comentario tiene dos líneas: la primera es «Dijo \"listo\" y se fue» y la segunda empieza con un "
        "tabulador seguido de «fin».",
        obj({"ruta": s(), "comentario": s()}),
        {"ruta": "C:\\datos\\nuevo\\informe.txt", "comentario": "Dijo \"listo\" y se fue\n\tfin"}, exact=True)
    yield Fixture(
        "c16-sedes", "unicode",
        "Devuelve los nombres de las sedes exactamente como están escritos y en este orden: «Ñandú Logística», "
        "«Zürich Süd», «東京オフィス», «Café ☕ Norte».",
        obj({"sedes": {"type": "array", "minItems": 4, "maxItems": 4, "items": s()}}),
        {"sedes": ["Ñandú Logística", "Zürich Süd", "東京オフィス", "Café ☕ Norte"]}, exact=True)
    yield Fixture(
        "c17-factura", "unicode",
        "Convierte a ISO 8601 y el código a mayúsculas: factura fa-0091 emitida el 3/2/2027 (día/mes/año) "
        "que vence el 5 de marzo de 2027.",
        obj({"codigo": s(pattern="^FA-[0-9]{4}$"), "emision": DATE, "vencimiento": DATE}),
        {"codigo": "FA-0091", "emision": "2027-02-03", "vencimiento": "2027-03-05"})
    yield Fixture(
        "c18-evento", "tool_args",
        "Crea la reunión «Revisión trimestral» el 2027-04-12 a las 09:30, de 45 minutos, en la sala Norte, con "
        "ana@ejemplo.es (obligatoria) y luis@ejemplo.es (opcional), en ese orden, y recordatorios 10 y 60 "
        "minutos antes.",
        obj({"titulo": s(), "fecha": DATE, "hora": HOUR, "duracion_min": i(minimum=1),
             "sala": s(enum=["Norte", "Sur", "Remota"]),
             "asistentes": {"type": "array", "minItems": 1, "items": obj({"email": s(), "obligatorio": {"type": "boolean"}})},
             "recordatorios_min": {"type": "array", "uniqueItems": True, "items": i(minimum=0)}}),
        {"titulo": "Revisión trimestral", "fecha": "2027-04-12", "hora": "09:30", "duracion_min": 45, "sala": "Norte",
         "asistentes": [{"email": "ana@ejemplo.es", "obligatorio": True}, {"email": "luis@ejemplo.es", "obligatorio": False}],
         "recordatorios_min": [10, 60]}, tool="crear_evento", unordered=("recordatorios_min",))
    yield Fixture(
        "c19-archivo", "tool_args",
        "Escribe el archivo config/app.ini sin sobrescribirlo si ya existe. Su contenido son exactamente estas "
        "tres líneas, sin salto de línea final:\n[app]\nnombre = \"Ñu\"\nruta = C:\\tmp\\app",
        obj({"ruta": s(), "contenido": s(), "sobrescribir": {"type": "boolean"}}),
        {"ruta": "config/app.ini", "contenido": "[app]\nnombre = \"Ñu\"\nruta = C:\\tmp\\app", "sobrescribir": False},
        tool="escribir_archivo", exact=True)
    yield Fixture(
        "c20-programar", "tool_args",
        "Programa el despliegue de api (versión 3.1.0, 2 réplicas) y worker (versión 3.1.0, 4 réplicas), en ese "
        "orden, en la región eu-south-2, con migraciones y sin tráfico canario (porcentaje 0).",
        obj({"region": s(enum=["eu-west-1", "eu-south-2", "us-east-1"]),
             "servicios": {"type": "array", "minItems": 1, "items": obj(
                 {"nombre": s(), "version": s(pattern=r"^\d+\.\d+\.\d+$"), "replicas": i(minimum=1)})},
             "migraciones": {"type": "boolean"},
             "canario": obj({"activo": {"type": "boolean"}, "porcentaje": i(minimum=0, maximum=100)})}),
        {"region": "eu-south-2", "servicios": [dict(nombre="api", version="3.1.0", replicas=2),
                                               dict(nombre="worker", version="3.1.0", replicas=4)],
         "migraciones": True, "canario": {"activo": False, "porcentaje": 0}}, tool="programar_despliegue")
    yield Fixture(
        "c21-suma", "control",
        "Suma los importes 120, 45 y 35.",
        obj({"total": i()}), {"total": 120 + 45 + 35})
    yield Fixture(
        "c22-dia", "control",
        "¿Qué día de la semana es el 2027-01-01? Escríbelo en minúsculas y sin tilde.",
        obj({"dia": s(enum=list(weekday))}),
        {"dia": weekday[calendar.weekday(2027, 1, 1)]})


def leaves(value, path=()):
    """Facts: each scalar, and each list of scalars as one value."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, path + (key,))
    elif isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        for n, item in enumerate(value):
            yield from leaves(item, path + (n,))
    else:
        yield path, value


def lengths(value, path=()):
    """Every list of containers, with its expected length. Leaves alone would miss appended items."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from lengths(item, path + (key,))
    elif isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        yield path, len(value)
        for n, item in enumerate(value):
            yield from lengths(item, path + (n,))


def label(path):
    return "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in path)


def build():
    result = []
    for fixture in _fixtures():
        jsonschema.check_schema(fixture.schema)
        facts = tuple(leaves(fixture.expected)) + tuple(((p,), None) for p in fixture.absent)
        result.append(Fixture(**{**fixture.__dict__, "facts": facts}))
    if len({f.id for f in result}) != len(result):
        raise ValueError("duplicate fixture id")
    return result


FIXTURES = build()
SUITE_SHA256 = None  # set after the request helpers are defined


# Semantic oracle. It reads only the facts, never the schema.

def _text(value, exact):
    """Exact fixtures keep every character. Elsewhere case, accents and spacing carry no meaning."""
    if exact:
        return unicodedata.normalize("NFC", str(value))
    value = "".join(c for c in unicodedata.normalize("NFKD", str(value)) if not unicodedata.combining(c))
    return " ".join(value.split()).casefold()


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and re.fullmatch(r"\s*-?\d+(?:[.,]\d+)?\s*", value):
        return float(value.replace(",", "."))
    return None


BOOLEAN = {"true": True, "false": False, "sí": True, "si": True, "no": False}


def same_value(answer, expected, exact=False):
    if expected is None:
        return answer is None
    if isinstance(expected, bool):
        if isinstance(answer, str):
            answer = BOOLEAN.get(answer.strip().casefold(), answer)
        return answer is expected
    if isinstance(expected, (int, float)):
        number = _number(answer)
        return number is not None and math.isclose(number, expected, abs_tol=1e-9)
    if isinstance(expected, list):
        return isinstance(answer, list) and len(answer) == len(expected) and all(
            same_value(a, b, exact) for a, b in zip(answer, expected))
    return isinstance(answer, (str, int, float)) and not isinstance(answer, bool) and \
        _text(answer, exact) == _text(expected, exact)


_MISSING = object()


def lookup(value, path):
    for part in path:
        if isinstance(part, int):
            if not isinstance(value, list) or part >= len(value):
                return _MISSING
        elif not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def semantic(value, fixture):
    """Per-fact findings ``match``, ``mismatch`` or ``missing``. Extra keys are not a semantic matter."""
    findings = {}
    absent = {(p,) for p in fixture.absent}
    for path, expected in fixture.facts:
        answer = lookup(value, path)
        if answer is _MISSING:
            # Only a fact declared absent may be missing. A required null must still be present.
            findings[label(path)] = "match" if path in absent else "missing"
            continue
        if path in absent and answer == "":
            answer = None
        if path in [(p,) if isinstance(p, str) else p for p in fixture.unordered] and \
                isinstance(answer, list) and len(answer) == len(expected):
            remaining = list(expected)
            for item in answer:
                hit = next((n for n, ref in enumerate(remaining) if same_value(item, ref, fixture.exact)), None)
                if hit is None:
                    break
                remaining.pop(hit)
            findings[label(path)] = "mismatch" if remaining else "match"
            continue
        findings[label(path)] = "match" if same_value(answer, expected, fixture.exact) else "mismatch"
    for path, size in lengths(fixture.expected):
        # An extra, fabricated element (an order line, an attendee) is a wrong answer, not a harmless addition.
        found = lookup(value, path)
        if isinstance(found, list) and len(found) != size:
            findings[label(path) + ".length"] = "mismatch"
    return findings


# Spanish number words up to ten. "un" is left out: it is usually an article.
WORDS = {"cero": 0, "ningun": 0, "ninguno": 0, "ninguna": 0, "uno": 1, "una": 1, "dos": 2, "tres": 3,
         "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10}
NUMBER = re.compile(r"(?<![\w])-?\d{1,3}(?:[.\s]\d{3})+(?![\d,])|(?<![\w.,])-?\d+(?:[.,]\d+)?")


def free_findings(text, fixture):
    """Presence oracle for the unconstrained answer. Booleans and nulls cannot be checked this way."""
    body = _text(text, False)
    numbers = set()
    for token in NUMBER.findall(text):
        token = token.replace(" ", "")
        if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", token):
            token = token.replace(".", "")
        numbers.add(float(token.replace(",", ".")))
    numbers.update(float(WORDS[w]) for w in re.findall(r"\w+", body) if w in WORDS)
    findings = {}
    for path, expected in fixture.facts:
        values = expected if isinstance(expected, list) else [expected]
        # Absence cannot be proven by presence: nulls, booleans and empty lists are not assessable.
        if expected is None or not values or any(isinstance(v, bool) for v in values):
            findings[label(path)] = "not_assessable"
            continue
        ok = all(float(v) in numbers if isinstance(v, (int, float)) else _text(v, False) in body for v in values)
        findings[label(path)] = "match" if ok else "missing"
    return findings


# Requests and grading.

def instruction(fixture, mode):
    contract = canonical(fixture.schema)
    if mode in ("prompt", "schema"):
        return (fixture.task + "\n\nResponde únicamente con un objeto JSON válido que cumpla este esquema, sin "
                "texto adicional y sin bloques de código.\nEsquema: " + contract)
    if mode == "tool":
        return (fixture.task + f"\n\nLlama una sola vez a la herramienta «{fixture.tool}» con estos datos como "
                "argumentos. Sus parámetros siguen este esquema.\nEsquema: " + contract)
    names = ", ".join(dict.fromkeys(re.sub(r"\[\d+\]", "[]", label(p))[2:] for p, v in fixture.facts if v is not None))
    return (fixture.task + "\n\nResponde en lenguaje natural, sin JSON ni bloques de código, en las mismas "
            "unidades que se piden. Menciona todos estos datos: " + names)


def request_for(fixture, mode, capabilities=None):
    request = {"messages": [{"role": "user", "content": instruction(fixture, mode)}]}
    if mode == "schema":
        request["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "respuesta", "strict": True, "schema": fixture.schema}}
    if mode == "tool":
        request["tools"] = [{"type": "function", "function": {
            "name": fixture.tool, "description": "Registrar el resultado de la tarea.", "parameters": fixture.schema}}]
        if available(capabilities or {"tool_choice": "declared"}, "tool_choice"):
            request["tool_choice"] = {"type": "function", "function": {"name": fixture.tool}}
    return request


def grade(fixture, mode, message, finish=None):
    """Independent syntax, schema and semantic outcomes for one response message."""
    record = {"syntax": "not_applicable", "schema": "not_applicable", "semantic": "unknown", "reasons": [],
              "diagnostics": {}}
    reasons, diagnostics = record["reasons"], record["diagnostics"]
    if finish == "length":
        reasons.append("output_length")
    if mode == "free":
        findings = free_findings(message.get("content") or "", fixture)
        checked = [v for v in findings.values() if v != "not_assessable"]
        record["semantic"] = "pass" if checked and all(v == "match" for v in checked) else "fail"
        diagnostics["facts"] = findings
        record["outcome"] = "pass" if record["semantic"] == "pass" else "semantic_failure"
        if record["semantic"] == "fail":
            reasons.append("semantic_mismatch")
        return record
    calls = message.get("tool_calls") or []
    decoded = False
    if mode == "tool":
        functions = [c.get("function") if isinstance(c, dict) else None for c in calls]
        names = [str(f.get("name")) if isinstance(f, dict) else None for f in functions]
        diagnostics["tool_calls"] = names[:8]
        problem = ("no_call" if not calls else "multiple_calls" if len(calls) > 1
                   else "wrong_tool" if names != [fixture.tool] else None)
        if problem:
            record.update(syntax="unknown", schema="unknown", outcome="tool_invocation_failure")
            reasons.append(problem)
            return record
        raw = functions[0].get("arguments")
        if isinstance(raw, dict):
            # The server decoded the arguments itself: there is no raw text to judge, so syntax is not
            # credited. Schema and semantics are still graded on the object.
            decoded = True
            diagnostics["server_decoded_arguments"] = True
    else:
        raw = message.get("content")
        if calls:
            diagnostics["unexpected_tool_calls"] = len(calls)
    if decoded:
        value = raw
        record["syntax"] = "not_applicable"
    else:
        raw = raw if isinstance(raw, str) else ""
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            # Strict means strict. A repair is reported only as a diagnostic and never credited.
            diagnostics["recoverable"] = normalize.extract(raw)[0] == "ok"
            record.update(syntax="fail", schema="unknown", outcome="invalid_json")
            reasons.append("invalid_json_syntax")
            return record
        record["syntax"] = "pass"
    violations = jsonschema.errors(value, fixture.schema)
    record["schema"] = "fail" if violations else "pass"
    diagnostics["schema_errors"] = [f"{p}:{k}" for p, k in violations[:20]]
    findings = semantic(value, fixture)
    diagnostics["facts"] = findings
    record["semantic"] = "pass" if all(v == "match" for v in findings.values()) else "fail"
    if violations:
        reasons.append("schema_mismatch")
    if record["semantic"] == "fail":
        reasons.append("semantic_mismatch")
    record["outcome"] = ("pass" if not violations and record["semantic"] == "pass" else
                         "schema_failure" if violations else "semantic_failure")
    return record


def probe(backend):
    """Ask the backend whether it accepts each optional feature. Accepted is not proof of enforcement."""
    tiny = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
            "additionalProperties": False}
    base = {"messages": [{"role": "user", "content": "Responde {\"ok\": true}"}], "max_tokens": 16}
    tool = {"type": "function", "function": {"name": "ok", "description": "ok", "parameters": tiny}}
    trials = {
        "json_schema": dict(base, response_format={"type": "json_schema", "json_schema": {
            "name": "probe", "strict": True, "schema": tiny}}),
        "tools": dict(base, tools=[tool]),
        "tool_choice": dict(base, tools=[tool], tool_choice={"type": "function", "function": {"name": "ok"}}),
    }
    found = {}
    for name, payload in trials.items():
        try:
            message_of(backend.chat(payload)[0])
            found[name] = "accepted"
        except Rejected:
            found[name] = "rejected"
    return found


def available(capabilities, name):
    return capabilities.get(name) in ("accepted", "declared")


def supported(mode, capabilities):
    need = {"schema": "json_schema", "tool": "tools"}.get(mode)
    return need is None or available(capabilities, need)


def forced(mode, capabilities):
    """Tool mode without ``tool_choice`` only asks for the call. It is reported as its own configuration."""
    return mode == "tool" and available(capabilities, "tool_choice")


def fixture_sha256(fixture, mode, settings, capabilities):
    return digest([SUITE, VERSION, fixture.id, mode, settings, request_for(fixture, mode, capabilities),
                   fixture.expected, [[label(p), v] for p, v in fixture.facts], fixture.exact])


def suite_digest():
    """Identity of every v1 fixture, request and oracle input. Tests pin it."""
    return digest([[f.id, f.category, f.task, f.schema, f.expected, [[label(p), v] for p, v in f.facts], f.exact,
                    f.tool, f.unordered, [request_for(f, m) for m in MODES]] for f in FIXTURES])


def attempt(fixture, mode, backend, capabilities):
    row = {"suite": SUITE, "version": VERSION, "suite_sha256": SUITE_SHA256, "fixture": fixture.id,
           "category": fixture.category, "mode": mode,
           "model": backend.model, "settings": backend.settings, "capabilities": capabilities,
           "fixture_sha256": fixture_sha256(fixture, mode, backend.settings, capabilities)}
    if not supported(mode, capabilities):
        return dict(row, outcome="unsupported", syntax="not_applicable", schema="not_applicable",
                    semantic="not_applicable", reasons=["unsupported_feature"], diagnostics={})
    if mode == "tool":
        row["forced"] = forced(mode, capabilities)
    try:
        response, seconds = backend.chat(request_for(fixture, mode, capabilities))
        message, finish = message_of(response)
    except Rejected as exc:
        return dict(row, outcome="unsupported", syntax="not_applicable", schema="not_applicable",
                    semantic="not_applicable", reasons=["backend_rejected"], diagnostics={"error": str(exc)[:500]})
    except Infrastructure as exc:
        # A server that breaks the protocol is never counted against the model.
        return dict(row, outcome="infrastructure", syntax="unknown", schema="unknown", semantic="unknown",
                    reasons=["infrastructure"], diagnostics={"error": str(exc)[:500]})
    graded = grade(fixture, mode, message, finish)
    raw = message.get("content") if mode != "tool" else canonical(message.get("tool_calls") or [])
    return dict(row, **graded, finish=finish, usage=usage(response), seconds=seconds, raw=(raw or "")[:MAX_RAW])


def run(backend, capabilities, modes=MODES, fixtures=None):
    fixtures = FIXTURES if fixtures is None else fixtures
    for n, fixture in enumerate(fixtures):
        # Rotate mode order so no configuration always runs first after a server warm-up.
        shift = n % len(modes)
        for mode in modes[shift:] + modes[:shift]:
            yield attempt(fixture, mode, backend, capabilities)


SUITE_SHA256 = suite_digest()

PUBLIC = ("suite", "version", "suite_sha256", "fixture", "category", "mode", "forced", "model", "label", "settings",
          "capabilities", "fixture_sha256", "outcome", "syntax", "schema", "semantic", "reasons", "finish", "usage", "seconds")


def public(row):
    """Export whitelist: no raw output, no schema error text beyond categorical outcomes."""
    return {k: row[k] for k in PUBLIC if k in row}


# Reporting.

UNSCORED = ("unsupported", "infrastructure")


def configuration(row):
    """Rows are only pooled within one model, label, settings, capability map and suite digest."""
    return canonical([row["model"], row.get("label", ""), row["settings"], row["capabilities"],
                      row.get("suite_sha256")])


def column(row):
    if row["mode"] == "tool" and row.get("forced") is False:
        return "tool (sin tool_choice)"
    return row["mode"]


def summary(rows):
    """Per mode: each dimension over the attempts where it was actually assessed."""
    by_mode = defaultdict(list)
    for row in rows:
        by_mode[column(row)].append(row)
    table = {}
    for mode, group in sorted(by_mode.items(), key=lambda kv: (MODES.index(kv[0].split()[0]), kv[0])):
        outcomes = Counter(r["outcome"] for r in group)
        scored = [r for r in group if r["outcome"] not in UNSCORED]

        def tally(key):
            decided = [r for r in scored if r[key] in ("pass", "fail")]
            return sum(r[key] == "pass" for r in decided), len(decided)
        table[mode] = {
            "attempts": len(group), "scored": len(scored), "unsupported": outcomes["unsupported"],
            "infrastructure": outcomes["infrastructure"], "syntax": tally("syntax"), "schema": tally("schema"),
            "semantic": tally("semantic"), "strict": (sum(all(r[k] == "pass" for k in ("syntax", "schema", "semantic")) for r in scored), len(scored)), "outcomes": dict(outcomes),
        }
    return table


def _section(rows):
    first = rows[0]
    seen = Counter((r["fixture"], column(r)) for r in rows)
    duplicated = [k for k, n in seen.items() if n > 1]
    if duplicated:
        raise ValueError(f"duplicate attempts in one configuration: {duplicated[:3]}")
    out = [f"## {first['model']} {first.get('label', '')}".rstrip(), "",
           "Ajustes: " + canonical(first["settings"]) + " · capacidades: " + canonical(first["capabilities"]), "",
           "| Modo | Puntuados | Sintaxis | Esquema | Semántica | Estricto | No soportado | Infraestructura |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    table = summary(rows)
    for mode, t in table.items():
        free = mode == "free"
        out.append(f"| {mode} | {t['scored']} | {'n/a' if free else rate(*t['syntax'])} | "
                   f"{'n/a' if free else rate(*t['schema'])} | {rate(*t['semantic'])} | "
                   f"{'n/a' if free else rate(*t['strict'])} | {t['unsupported']} | {t['infrastructure']} |")
    out += ["", "### Causas", "", "| Modo | " + " | ".join(OUTCOMES) + " |", "|---|" + "---:|" * len(OUTCOMES)]
    for mode, t in table.items():
        out.append(f"| {mode} | " + " | ".join(str(t["outcomes"].get(o, 0)) for o in OUTCOMES) + " |")
    modes = list(table)
    out += ["", "### Semántica por categoría", "", "| Categoría | " + " | ".join(modes) + " |",
            "|---|" + "---:|" * len(modes)]
    cells = defaultdict(lambda: [0, 0])
    for r in rows:
        if r["outcome"] not in UNSCORED and r["semantic"] in ("pass", "fail"):
            cell = cells[r["category"], column(r)]
            cell[0] += r["semantic"] == "pass"
            cell[1] += 1
    for category in dict.fromkeys(f.category for f in FIXTURES):
        out.append(f"| {category} | " + " | ".join(rate(*cells[category, m]) for m in modes) + " |")
    pairs = Counter()
    index = {(r["fixture"], column(r)): r for r in rows}
    for fixture in sorted({r["fixture"] for r in rows}):
        free = index.get((fixture, "free"))
        if not free or free["semantic"] not in ("pass", "fail"):
            continue
        for mode in modes:
            other = index.get((fixture, mode))
            if mode != "free" and other and other["semantic"] in ("pass", "fail"):
                pairs[mode, other["semantic"] == "pass", free["semantic"] == "pass"] += 1
    if pairs:
        out += ["", "### Emparejado con la respuesta libre", "",
                "Mismo fixture y misma pregunta. Solo cuenta fixtures con la semántica decidida en ambos modos.", "",
                "| Modo | Ambas bien | Solo con contrato | Solo libre | Ambas mal |", "|---|---:|---:|---:|---:|"]
        for mode in modes:
            if any(k[0] == mode for k in pairs):
                out.append(f"| {mode} | {pairs[mode, True, True]} | {pairs[mode, True, False]} | "
                           f"{pairs[mode, False, True]} | {pairs[mode, False, False]} |")
    return out


def report(rows):
    """One section per configuration. Rows from different configurations are never pooled."""
    groups = defaultdict(list)
    for row in rows:
        groups[configuration(row)].append(row)
    out = [f"# Contratos de salida (suite {SUITE} v{VERSION})", "",
           "Cada dimensión se calcula sobre los intentos en que se pudo evaluar: el esquema y la semántica solo "
           "cuando hubo JSON legible y la llamada correcta. «Estricto» exige las tres y se calcula sobre todos los "
           "intentos puntuados. Los modos no soportados y los fallos de infraestructura no puntúan."]
    for key in sorted(groups):
        out += [""] + _section(groups[key])
    return "\n".join(out) + "\n"


def check():
    """Self-test of every fixture: the reference validates and both oracles accept it."""
    problems = []
    for fixture in FIXTURES:
        if jsonschema.errors(fixture.expected, fixture.schema):
            problems.append(f"{fixture.id}: reference violates its schema")
        if any(v != "match" for v in semantic(fixture.expected, fixture).values()):
            problems.append(f"{fixture.id}: semantic oracle rejects the reference")
        rendered = "\n".join(f"{label(p)}: {', '.join(map(str, v)) if isinstance(v, list) else v}"
                             for p, v in fixture.facts)
        if any(v == "missing" for v in free_findings(rendered, fixture).values()):
            problems.append(f"{fixture.id}: free-text oracle rejects the reference")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m benchmancer.contracts", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Validate the fixtures offline")
    go = sub.add_parser("run", help="Run the suite against a Chat Completions server")
    go.add_argument("--url", required=True, help="Server root without /v1")
    go.add_argument("--model", required=True)
    go.add_argument("--label", default="", help="Engine revision, quantization and serving configuration")
    go.add_argument("--out", required=True, help="New JSONL file")
    go.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    go.add_argument("--only", nargs="+", help="Fixture ids")
    go.add_argument("--effort", default="default", help="reasoning_effort, or default to omit it")
    go.add_argument("--max-tokens", type=int, default=2048)
    caps = go.add_mutually_exclusive_group(required=True)
    caps.add_argument("--probe", action="store_true", help="Ask the server which features it accepts")
    caps.add_argument("--capabilities", nargs="*", choices=("json_schema", "tools", "tool_choice"),
                      help="Declare supported features without probing")
    rep = sub.add_parser("report", help="Markdown summary of one or more runs")
    rep.add_argument("runs", nargs="+")
    args = parser.parse_args(argv)
    if args.command == "check":
        problems = check()
        print("\n".join(problems) or f"{len(FIXTURES)} fixtures OK")
        return 1 if problems else 0
    if args.command == "report":
        rows = [r for path in args.runs for r in read_rows(path, SUITE, VERSION)]
        sys.stdout.write(report(rows))
        return 0
    settings = {"temperature": 0, "max_tokens": args.max_tokens}
    if args.effort != "default":
        settings["reasoning_effort"] = args.effort
    backend = Backend(args.url, args.model, settings)
    try:
        capabilities = probe(backend) if args.probe else None
    except Infrastructure as exc:
        print(f"capability probe failed, nothing written: {exc}", file=sys.stderr)
        return 2
    capabilities = capabilities or {
        k: "declared" if k in args.capabilities else "not_declared" for k in ("json_schema", "tools", "tool_choice")}
    fixtures = [f for f in FIXTURES if not args.only or f.id in args.only]
    if not fixtures:
        parser.error("no fixture selected")
    errors = 0
    rows = (dict(r, label=args.label) for r in run(backend, capabilities, tuple(args.modes), fixtures))
    for row in write_rows(args.out, rows):
        print(row["fixture"], row["mode"], row["outcome"], row.get("seconds", "-"), flush=True)
        errors += row["outcome"] == "infrastructure"
        if errors >= 3:
            print("three infrastructure errors, stopping", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
