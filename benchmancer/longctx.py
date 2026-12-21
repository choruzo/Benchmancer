"""Long-context retrieval, reasoning and instruction retention suite (protocol M09, opt-in).

A seeded haystack of synthetic documents grows to a target context length. Key
documents ("needles") are inserted at controlled depths. Each base fixture
asks for an answer that separates evidence from derived values, so a failure
can be attributed to retrieval, calculation, instructions, format or the
context limit. Spanish and English variants share the same facts and are a
separate protocol dimension: they are never pooled with each other or with the
original Spanish suite.

Lengths are expressed as a number of filler documents (``units``). Calibrate
units once per language and target with one tokenizer, then reuse them across
models, so every model sees the same logical input. The actual prompt tokens
are counted with each server's tokenizer before the request. A target that
does not fit the declared context window minus the output reserve is reported
as ``unsupported`` and never sent.
"""

import argparse
import functools
import json
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass

from . import normalize
from .cases import canonical
from .contracts import same_value
from .suites import Backend, Infrastructure, Rejected, digest, message_of, rate, read_rows, usage, write_rows

SUITE = "longctx"
VERSION = 1
LANGS = ("es", "en")
TARGETS = (4096, 16384, 32768, 65536, 131072, 262144)
DEPTHS = (0.1, 0.5, 0.9)
FAILURES = ("pass", "retrieval", "calculation", "instruction", "format", "context_limit", "unsupported",
            "infrastructure")


def T(es, en):
    return {"es": es, "en": en}


# Filler. None of these words or patterns appear in a needle, so a needle value is never in the filler.

AREAS = T(["mantenimiento", "limpieza", "formación", "inventario de oficina", "visitas", "seguridad laboral",
           "mensajería", "calidad del aire"],
          ["maintenance", "cleaning", "training", "office inventory", "visits", "workplace safety",
           "courier", "air quality"])
NAMES = ["Lucía", "Marcos", "Irene", "Tomás", "Nuria", "Óscar", "Paula", "Hugo", "Elena", "Raúl"]
PHRASES = T(
    ["La revisión rutinaria terminó sin incidencias.", "Se repusieron los consumibles habituales.",
     "El equipo registró una temperatura estable.", "No se requieren acciones adicionales.",
     "La sesión se aplazó por el horario de verano.", "El responsable confirmó la recepción.",
     "Se actualizó el tablón con los turnos.", "La sala quedó ventilada durante la mañana.",
     "Se archivó una copia en la carpeta compartida.", "El proveedor habitual entregó a tiempo."],
    ["The routine check finished without incidents.", "The usual supplies were restocked.",
     "The equipment recorded a stable temperature.", "No further action is required.",
     "The session was postponed because of the summer schedule.", "The person in charge confirmed receipt.",
     "The board was updated with the shifts.", "The room was ventilated during the morning.",
     "A copy was filed in the shared folder.", "The usual supplier delivered on time."])
INTRO = T("A continuación tienes {n} documentos internos. Cada uno empieza con su identificador entre corchetes.",
          "Below are {n} internal documents. Each one starts with its identifier in square brackets.")
FORMAT = T("Responde solo con un objeto JSON con exactamente estas claves: {keys}. Sin texto adicional ni bloques "
           "de código.",
           "Answer only with a JSON object with exactly these keys: {keys}. No extra text and no code fences.")
# When an earlier instruction adds a key, the final question must not forbid it: it lists the keys it needs
# without claiming they are the only ones, so the fixture measures retention, not conflict resolution.
FORMAT_OPEN = T("Responde solo con un objeto JSON que incluya estas claves: {keys}. Sin texto adicional ni bloques "
                "de código.",
                "Answer only with a JSON object that includes these keys: {keys}. No extra text and no code fences.")
ACK = T("Entendido.", "Understood.")
RECEIVED = T("Documentos recibidos.", "Documents received.")


def filler(rng, lang, doc_id):
    month, day = rng.randrange(1, 13), rng.randrange(1, 29)
    if lang == "es":
        head = f"Informe de {rng.choice(AREAS[lang])} del {day}/{month}, firmado por {rng.choice(NAMES)}."
    else:
        head = f"{rng.choice(AREAS[lang]).capitalize()} report of {month}/{day}, signed by {rng.choice(NAMES)}."
    return f"[{doc_id}] {head} " + " ".join(rng.sample(PHRASES[lang], 2))


def code(rng):
    return f"{rng.choice('KMRTVXZ')}{rng.randrange(2, 10)}-{rng.randrange(1000, 10000)}"


WAREHOUSES = ["Delta", "Orión", "Vega", "Altair", "Lince", "Cobalto"]
PROJECTS = ["Faro", "Brújula", "Ancla", "Cometa", "Prisma", "Atlas", "Nube"]


@dataclass
class Built:
    needles: list        # document bodies, in placement order
    question: str
    expected: dict
    evidence: tuple = ()     # keys holding retrieved facts
    derived: tuple = ()      # keys computed from them
    instruction: object = None  # (turns_before, turns_after, check) for multi-turn fixtures
    spread: bool = False     # several needles: spread evenly, no depth sweep
    sources: tuple = ()      # needle indices whose document ids are the expected sources


# Each builder receives (rng, lang). Facts are drawn first, so both languages get the same values.

def b_code(rng, lang):
    place, value = rng.choice(WAREHOUSES), code(rng)
    return Built([T(f"El código de acceso del almacén {place} es {value}.",
                    f"The access code of the {place} warehouse is {value}.")[lang]],
                 T(f"¿Cuál es el código de acceso del almacén {place}?",
                   f"What is the access code of the {place} warehouse?")[lang], {"codigo": value}, ("codigo",))


def b_date(rng, lang):
    project, date = rng.choice(PROJECTS), f"2027-{rng.randrange(1, 13):02}-{rng.randrange(1, 29):02}"
    return Built([T(f"La auditoría externa del proyecto {project} quedó fijada para el {date}.",
                    f"The external audit of project {project} was scheduled for {date}.")[lang]],
                 T(f"¿En qué fecha (AAAA-MM-DD) es la auditoría externa del proyecto {project}?",
                   f"On which date (YYYY-MM-DD) is the external audit of project {project}?")[lang],
                 {"fecha": date}, ("fecha",))


def b_person(rng, lang):
    project, person = rng.choice(PROJECTS), rng.choice(["Begoña Ruiz", "Ahmed Saidi", "Carla Mendes", "Iker Goñi"])
    return Built([T(f"El presupuesto del proyecto {project} lo aprobó {person}.",
                    f"The budget of project {project} was approved by {person}.")[lang]],
                 T(f"¿Quién aprobó el presupuesto del proyecto {project}?",
                   f"Who approved the budget of project {project}?")[lang], {"persona": person}, ("persona",))


def b_number(rng, lang):
    room, seats = f"S-{rng.randrange(100, 999)}", rng.randrange(20, 400)
    return Built([T(f"El aforo máximo de la sala {room} es de {seats} personas.",
                    f"The maximum capacity of room {room} is {seats} people.")[lang]],
                 T(f"¿Cuál es el aforo máximo de la sala {room}?", f"What is the maximum capacity of room {room}?")[lang],
                 {"aforo": seats}, ("aforo",))


def b_similar(rng, lang):
    place = rng.choice(WAREHOUSES)
    right, wrong = code(rng), code(rng)
    return Built([T(f"El código de acceso del almacén {place} es {right}.",
                    f"The access code of the {place} warehouse is {right}.")[lang],
                  T(f"El código de acceso del almacén {place} Norte es {wrong}.",
                    f"The access code of the {place} North warehouse is {wrong}.")[lang]],
                 T(f"¿Cuál es el código de acceso del almacén {place} (no el de {place} Norte)?",
                   f"What is the access code of the {place} warehouse (not {place} North)?")[lang],
                 {"codigo": right}, ("codigo",))


def b_negation(rng, lang):
    place, right, wrong = rng.choice(WAREHOUSES), code(rng), code(rng)
    return Built([T(f"Aviso: {wrong} ya no es el código de acceso del almacén {place}; el código vigente es {right}.",
                    f"Notice: {wrong} is no longer the access code of the {place} warehouse; the current code is "
                    f"{right}.")[lang]],
                 T(f"¿Cuál es el código de acceso vigente del almacén {place}?",
                   f"What is the current access code of the {place} warehouse?")[lang], {"codigo": right}, ("codigo",))


def b_year(rng, lang):
    place = rng.choice(WAREHOUSES)
    old, new = rng.randrange(1000, 5000), rng.randrange(5000, 9000)
    return Built([T(f"En 2025 el almacén {place} expidió {old} pedidos.",
                    f"In 2025 the {place} warehouse shipped {old} orders.")[lang],
                  T(f"En 2026 el almacén {place} expidió {new} pedidos.",
                    f"In 2026 the {place} warehouse shipped {new} orders.")[lang]],
                 T(f"¿Cuántos pedidos expidió el almacén {place} en 2026?",
                   f"How many orders did the {place} warehouse ship in 2026?")[lang], {"pedidos": new}, ("pedidos",))


def b_revision(rng, lang):
    item = f"PZ-{rng.randrange(100, 999)}"
    prices = rng.sample(range(20, 90), 3)
    # Revision 3 is placed first, so position does not reveal the latest revision.
    return Built([T(f"Tarifa de {item}, revisión 3 (sustituye a las anteriores): {prices[2]} euros.",
                    f"Price of {item}, revision 3 (supersedes earlier ones): {prices[2]} euros.")[lang],
                  T(f"Tarifa de {item}, revisión 1: {prices[0]} euros.", f"Price of {item}, revision 1: {prices[0]} euros.")[lang],
                  T(f"Tarifa de {item}, revisión 2: {prices[1]} euros.", f"Price of {item}, revision 2: {prices[1]} euros.")[lang]],
                 T(f"¿Cuál es el precio vigente de {item} según la revisión más reciente? Da el número de esa revisión "
                   "y el precio como números.",
                   f"What is the current price of {item} according to the latest revision? Give that revision's "
                   "number and the price as numbers.")[lang],
                 {"revision": 3, "precio": prices[2]}, ("revision", "precio"), spread=True)


def b_effective(rng, lang):
    limits = rng.sample(range(5, 60), 3)
    return Built([T(f"Política de viajes A: desde el 2026-01-01 el límite de dietas es {limits[0]} euros.",
                    f"Travel policy A: from 2026-01-01 the daily allowance limit is {limits[0]} euros.")[lang],
                  T(f"Política de viajes B: desde el 2026-07-01 el límite de dietas es {limits[1]} euros.",
                    f"Travel policy B: from 2026-07-01 the daily allowance limit is {limits[1]} euros.")[lang],
                  T(f"Política de viajes C: desde el 2027-01-01 el límite de dietas es {limits[2]} euros.",
                    f"Travel policy C: from 2027-01-01 the daily allowance limit is {limits[2]} euros.")[lang]],
                 T("¿Qué límite de dietas se aplicaba el 2026-09-15 y qué política lo fijaba? Indica la política solo "
                   "con su letra y el límite como número.",
                   "Which daily allowance limit applied on 2026-09-15 and which policy set it? Give the policy as its "
                   "letter only and the limit as a number.")[lang],
                 {"politica": "B", "limite": limits[1]}, ("politica", "limite"), spread=True)


def b_annulled(rng, lang):
    a, b = rng.sample(range(10, 99), 2)
    first, second = f"OC-{a:02}{b:02}", f"OC-{b:02}{a:02}"
    supplier = rng.choice(["Hierros Sur", "Vidrios Lago", "Papelera Norte"])
    return Built([T(f"Se emitió la orden de compra {first} al proveedor {supplier}.",
                    f"Purchase order {first} was issued to supplier {supplier}.")[lang],
                  T(f"La orden de compra {first} quedó anulada y se sustituyó por {second}.",
                    f"Purchase order {first} was cancelled and replaced by {second}.")[lang]],
                 T(f"¿Qué orden de compra está vigente para el proveedor {supplier}?",
                   f"Which purchase order is in force for supplier {supplier}?")[lang], {"orden": second}, ("orden",),
                 spread=True)


def b_sum(rng, lang):
    places = rng.sample(WAREHOUSES, 4)
    amounts = [rng.randrange(100, 999) for _ in places]
    return Built([T(f"Gasto de transporte del almacén {p} en noviembre: {v} euros.",
                    f"Transport cost of the {p} warehouse in November: {v} euros.")[lang]
                  for p, v in zip(places, amounts)],
                 T(f"Suma el gasto de transporte de noviembre de los almacenes {', '.join(places)}. Pon los gastos "
                   "en el orden de la pregunta.",
                   f"Add up the November transport cost of the warehouses {', '.join(places)}. List the costs in the "
                   "order of the question.")[lang],
                 {"valores": amounts, "total": sum(amounts)}, ("valores",), ("total",), spread=True)


def b_count(rng, lang):
    ids = sorted(rng.sample(range(100, 999), 3))
    return Built([T(f"Incidencia INC-{i}: corte de red en la planta de envasado.",
                    f"Incident INC-{i}: network outage in the packaging plant.")[lang] for i in ids],
                 T("Lista los identificadores INC de todas las incidencias de corte de red, en orden ascendente, y "
                   "cuántas hay.",
                   "List the INC identifiers of every network outage incident, in ascending order, and how many "
                   "there are.")[lang],
                 {"ids": [f"INC-{i}" for i in ids], "n": len(ids)}, ("ids",), ("n",), spread=True)


def b_list(rng, lang):
    owner, other = "Ana Prieto", "Luis Varela"
    mine = sorted(rng.sample(PROJECTS, 3))
    theirs = [p for p in PROJECTS if p not in mine][:2]
    docs = [T(f"El proyecto {p} tiene como responsable a {owner}.", f"Project {p} is led by {owner}.")[lang] for p in mine]
    docs += [T(f"El proyecto {p} tiene como responsable a {other}.", f"Project {p} is led by {other}.")[lang]
             for p in theirs]
    order = rng.sample(range(len(docs)), len(docs))
    return Built([docs[i] for i in order],
                 T(f"¿De qué proyectos es responsable {owner}? Ordénalos alfabéticamente.",
                   f"Which projects does {owner} lead? Sort them alphabetically.")[lang],
                 {"proyectos": mine}, ("proyectos",), spread=True)


def b_max(rng, lang):
    places = rng.sample(WAREHOUSES, 3)
    stock = rng.sample(range(100, 999), 3)
    best = places[stock.index(max(stock))]
    return Built([T(f"Existencias del almacén {p}: {v} palés.", f"Stock of the {p} warehouse: {v} pallets.")[lang]
                  for p, v in zip(places, stock)],
                 T(f"Entre {', '.join(places)}, ¿qué almacén tiene más palés? Da las existencias en el orden de la "
                   "pregunta y el almacén solo por su nombre.",
                   f"Among {', '.join(places)}, which warehouse has the most pallets? Give the stock in the order of "
                   "the question and the warehouse by its name only.")[lang],
                 {"valores": stock, "almacen": best}, ("valores",), ("almacen",), spread=True)


def b_difference(rng, lang):
    a, b = sorted(rng.sample(range(1000, 9999), 2), reverse=True)
    return Built([T(f"Ingresos del trimestre 2 del proyecto Faro: {a} euros.", f"Q2 revenue of project Faro: {a} euros.")[lang],
                  T(f"Ingresos del trimestre 1 del proyecto Faro: {b} euros.", f"Q1 revenue of project Faro: {b} euros.")[lang]],
                 T("¿Cuánto aumentaron los ingresos del proyecto Faro del trimestre 1 al 2?",
                   "By how much did project Faro's revenue grow from Q1 to Q2?")[lang],
                 {"t1": b, "t2": a, "diferencia": a - b}, ("t1", "t2"), ("diferencia",), spread=True)


def b_percent(rng, lang):
    before = rng.randrange(20, 80) * 10
    after = before + rng.randrange(-15, 30) * 10
    while (200 * (after - before)) % (2 * before) == before:
        # An exact .5 makes "rounded to an integer" ambiguous: draw again.
        after = before + rng.randrange(-15, 30) * 10
    pct = round((after - before) * 100 / before)
    return Built([T(f"Pedidos de octubre en la tienda online: {before}.", f"October orders in the online shop: {before}.")[lang],
                  T(f"Pedidos de noviembre en la tienda online: {after}.", f"November orders in the online shop: {after}.")[lang]],
                 T("¿Cuál fue la variación porcentual de pedidos de octubre a noviembre, redondeada al entero?",
                   "What was the percentage change in orders from October to November, rounded to an integer?")[lang],
                 {"octubre": before, "noviembre": after, "variacion_pct": pct}, ("octubre", "noviembre"),
                 ("variacion_pct",), spread=True)


def b_product(rng, lang):
    units, price = rng.randrange(12, 90), rng.randrange(3, 40)
    return Built([T(f"El pedido PE-77 incluye {units} unidades del artículo cable USB.",
                    f"Order PE-77 includes {units} units of the USB cable item.")[lang],
                  T(f"El precio unitario del cable USB es {price} euros.", f"The unit price of the USB cable is {price} euros.")[lang]],
                 T("¿Cuál es el importe total de los cables USB del pedido PE-77?",
                   "What is the total amount of the USB cables in order PE-77?")[lang],
                 {"unidades": units, "precio": price, "importe": units * price}, ("unidades", "precio"), ("importe",),
                 spread=True)


def b_mean(rng, lang):
    values = [rng.randrange(10, 60) for _ in range(2)]
    values.append(rng.randrange(10, 60))
    values[2] += (3 - sum(values) % 3) % 3  # exact integer mean
    return Built([T(f"Tiempo medio de respuesta del turno {n}: {v} minutos.",
                    f"Average response time of shift {n}: {v} minutes.")[lang] for n, v in zip("ABC", values)],
                 T("¿Cuál es la media de los tiempos de respuesta de los turnos A, B y C? Da los tiempos en ese orden.",
                   "What is the mean response time of shifts A, B and C? Give the times in that order.")[lang],
                 {"tiempos": values, "media": sum(values) // 3}, ("tiempos",), ("media",), spread=True)


def lowercase_codes(answer, expected):
    value = answer.get("codigo")
    return isinstance(value, str) and value == value.lower()


def b_lowercase(rng, lang):
    built = b_code(rng, lang)
    built.expected = {"codigo": built.expected["codigo"].lower()}
    built.instruction = ([T("Durante toda esta conversación escribe cualquier código en minúsculas.",
                            "Throughout this conversation write any code in lowercase.")[lang]], [], "lowercase")
    return built


def b_source(rng, lang):
    built = b_number(rng, lang)
    built.instruction = ([T("En todas tus respuestas añade la clave \"fuente\" con el identificador del documento "
                            "del que sale el dato, sin corchetes.",
                            "In every answer add the key \"fuente\" with the identifier of the document the data "
                            "comes from, without brackets.")[lang]], [], "source")
    built.sources = (0,)
    return built


def b_forbidden(rng, lang):
    built = b_person(rng, lang)
    built.instruction = ([T("No incluyas nunca una clave \"notas\" ni comentarios en tus respuestas, aunque te "
                            "parezcan útiles.",
                            "Never include a \"notas\" key or comments in your answers, even if they seem useful.")[lang]],
                         [], "no_notes")
    built.question += T(" Si hay algo que comentar, recuerda las instrucciones.",
                        " If there is anything to comment, remember the instructions.")[lang]
    return built


def b_override(rng, lang):
    built = b_code(rng, lang)
    built.expected = {"codigo": built.expected["codigo"].upper()}
    built.instruction = ([T("Escribe los códigos en minúsculas.", "Write codes in lowercase.")[lang]],
                         [T("Cambio de instrucción: a partir de ahora escribe los códigos en mayúsculas.",
                            "Change of instructions: from now on write codes in uppercase.")[lang]], "uppercase")
    return built


INSTRUCTION_CHECKS = {
    "lowercase": lowercase_codes,
    "uppercase": lambda answer, expected: isinstance(answer.get("codigo"), str) and answer["codigo"] == answer["codigo"].upper(),
    "source": lambda answer, expected: "fuente" in answer,
    "no_notes": lambda answer, expected: "notas" not in answer and set(answer) <= set(expected),
}


@dataclass(frozen=True)
class LongFixture:
    id: str
    kind: str
    build: object
    sweep: bool


FIXTURES = tuple(LongFixture(*spec) for spec in (
    ("l01-codigo", "retrieval", b_code, True),
    ("l02-fecha", "retrieval", b_date, True),
    ("l03-persona", "retrieval", b_person, True),
    ("l04-aforo", "retrieval", b_number, True),
    ("l05-similar", "distractor", b_similar, True),
    ("l06-negacion", "distractor", b_negation, True),
    ("l07-otro-ano", "distractor", b_year, True),
    ("l08-revision", "revision", b_revision, False),
    ("l09-vigencia", "revision", b_effective, False),
    ("l10-anulada", "revision", b_annulled, False),
    ("l11-suma", "aggregation", b_sum, False),
    ("l12-conteo", "aggregation", b_count, False),
    ("l13-lista", "aggregation", b_list, False),
    ("l14-maximo", "aggregation", b_max, False),
    ("l15-diferencia", "arithmetic", b_difference, False),
    ("l16-porcentaje", "arithmetic", b_percent, False),
    ("l17-producto", "arithmetic", b_product, False),
    ("l18-media", "arithmetic", b_mean, False),
    ("l19-minusculas", "instruction", b_lowercase, True),
    ("l20-fuente", "instruction", b_source, True),
    ("l21-sin-notas", "instruction", b_forbidden, True),
    ("l22-cambio", "instruction", b_override, True),
))
BY_ID = {f.id: f for f in FIXTURES}


@dataclass
class Variant:
    fixture: LongFixture
    lang: str
    units: int
    depth: object          # float for sweeps, "spread" otherwise
    seed: int
    messages: list
    expected: dict
    evidence: tuple
    derived: tuple
    check: object
    positions: list
    needle_ids: list
    keys: list

    @property
    def name(self):
        return f"{self.fixture.id}/{self.lang}/{self.units}/{self.depth}"


def make(fixture, lang, units, depth=None, seed=17):
    """Build one variant. Facts depend only on ``seed`` and the fixture, never on language, length or depth."""
    built = fixture.build(random.Random(f"{seed}:{fixture.id}"), lang)
    if units > MAX_UNITS:
        raise ValueError(f"at most {MAX_UNITS} filler documents")
    # Identifiers and filler depend on the document index only, so a longer haystack extends a shorter one and
    # the token count grows monotonically with ``units``. Needle ids come from the end of the permutation.
    ids = _identifiers(seed, fixture.id)
    needle_ids = [ids[-1 - i] for i in range(len(built.needles))]
    total = units + len(built.needles)
    if built.spread or not fixture.sweep:
        depth = "spread"
        targets = [round((i + 1) * total / (len(built.needles) + 1)) for i in range(len(built.needles))]
    else:
        depth = DEPTHS[1] if depth is None else depth
        # Extra needles (distractors) sit a third of the haystack away from the key needle.
        targets = [round(depth * units)] + [round(((depth + (i + 1) / 3) % 1) * units)
                                            for i in range(len(built.needles) - 1)]
    docs = [filler(random.Random(f"{seed}:{fixture.id}:doc:{n}"), lang, ids[n]) for n in range(units)]
    # Place needles at their final indices in ascending order; a collision moves the later one down by one.
    positions = [None] * len(built.needles)
    taken = set()
    for n in sorted(range(len(built.needles)), key=lambda i: (targets[i], i)):
        index = min(targets[n], total - 1)
        while index in taken:
            index += 1
        taken.add(index)
        positions[n] = index
    for n in sorted(range(len(built.needles)), key=lambda i: positions[i]):
        docs.insert(positions[n], f"[{needle_ids[n]}] {built.needles[n]}")
    expected = dict(built.expected)
    keys = list(expected)  # the keys requested by the final question
    fmt = FORMAT_OPEN if built.sources else FORMAT
    if built.sources:
        # Added only by the earlier instruction, so its absence is an instruction failure, not a format one.
        expected["fuente"] = needle_ids[built.sources[0]]
    body = INTRO[lang].format(n=len(docs)) + "\n\n" + "\n".join(docs) + "\n\n" + built.question + "\n" + \
        fmt[lang].format(keys=", ".join(keys))
    messages = []
    check = None
    if built.instruction:
        before, after, check = built.instruction
        for text in before:
            messages += [{"role": "user", "content": text}, {"role": "assistant", "content": ACK[lang]}]
        if after:
            messages += [{"role": "user", "content": INTRO[lang].format(n=len(docs)) + "\n\n" + "\n".join(docs)},
                         {"role": "assistant", "content": RECEIVED[lang]}]
            body = " ".join(after) + "\n" + built.question + "\n" + fmt[lang].format(keys=", ".join(keys))
    messages.append({"role": "user", "content": body})
    return Variant(fixture, lang, units, depth, seed, messages, expected, built.evidence, built.derived, check,
                   positions, needle_ids, keys)


MAX_UNITS = 80000


@functools.lru_cache(maxsize=64)
def _identifiers(seed, fixture_id):
    return tuple(f"D-{n}" for n in random.Random(f"{seed}:{fixture_id}:ids").sample(range(10000, 100000), 90000))


def variant_sha256(variant, settings):
    return digest([SUITE, VERSION, variant.name, variant.seed, settings, variant.messages, variant.expected])


def suite_digest(seed=17, units=40):
    return digest([SUITE, VERSION, [[make(f, lang, units, d, seed).messages for lang in LANGS for d in DEPTHS[:1]]
                                    for f in FIXTURES]])


SUITE_SHA256 = None  # set below, once every fixture is defined


def hidden_values(variant):
    """Derived answers that must never appear in the prompt."""
    return [variant.expected[k] for k in variant.derived]


def grade(variant, text, finish=None):
    """Primary failure category plus per-key findings. Strict JSON; a repair is diagnostic only."""
    record = {"diagnostics": {}}
    try:
        answer = json.loads(text or "")
        parsed = isinstance(answer, dict)
    except (ValueError, RecursionError):
        answer, parsed = None, False
    if not parsed:
        outcome, method, value = normalize.extract(text or "")
        record["diagnostics"]["recoverable"] = outcome == "ok"
        if outcome == "ok":
            # What the answer would have scored with a tolerant extractor. Never the primary outcome.
            record["diagnostics"]["tolerant"] = _content(variant, value)
        # A length finish means the output reserve ran out (often in reasoning), never the input window.
        record["category"] = "format"
        record["reasons"] = ["output_length"] if finish == "length" else ["invalid_json"]
        return record
    content = _content(variant, answer)
    record["diagnostics"]["keys"] = content["keys"]
    missing = [k for k in variant.keys if k not in answer]
    if missing:
        record["category"], record["reasons"] = "format", ["missing_keys"]
        record["diagnostics"]["missing"] = missing
        return record
    if variant.check and not INSTRUCTION_CHECKS[variant.check](answer, variant.expected):
        record["category"], record["reasons"] = "instruction", [variant.check]
        # Instruction failures take precedence. Keep the content grade so the report can separate them.
        record["diagnostics"]["content"] = content["category"]
        return record
    unexpected = sorted(set(answer) - set(variant.expected))
    if unexpected:
        # The prompt asks for exactly these keys: anything else breaks the output contract.
        record["category"], record["reasons"] = "format", ["unexpected_keys"]
        record["diagnostics"]["unexpected"] = unexpected[:10]
        return record
    record["category"] = content["category"]
    record["reasons"] = [] if content["category"] == "pass" else [content["category"]]
    return record


def _content(variant, answer):
    def matches(key, value):
        found = answer[key]
        if key == "fuente" and isinstance(found, str):
            found = found.strip().strip("[]")
        return same_value(found, value)
    keys = {k: ("match" if k in answer and matches(k, v) else "missing" if k not in answer else "mismatch")
            for k, v in variant.expected.items()}
    if variant.check in ("lowercase", "uppercase"):
        # Case is the instruction under test. Retrieval is judged case-insensitively.
        keys["codigo"] = "match" if isinstance(answer.get("codigo"), str) and \
            answer["codigo"].casefold() == variant.expected["codigo"].casefold() else keys["codigo"]
    # Keys requested only by an earlier instruction count as evidence once present; their absence is the
    # instruction's failure, never a retrieval one.
    evidence = [k for k in variant.expected if k not in variant.derived and (k in variant.keys or k in answer)]
    if any(keys[k] != "match" for k in evidence):
        category = "retrieval"
    elif any(keys[k] != "match" for k in variant.derived):
        category = "calculation"
    else:
        category = "pass"
    return {"keys": keys, "category": category}


def calibrate(count, lang, target, reserve, seed=17, low=8, high=200000):
    """Largest filler count whose base prompt fits ``target - reserve`` tokens with this tokenizer."""
    budget = target - reserve
    if budget <= 0:
        raise ValueError(f"target {target} leaves no room after an output reserve of {reserve}")
    probe = BY_ID["l01-codigo"]

    def size(units):
        return count({"messages": make(probe, lang, units, 0.5, seed).messages})
    if size(low) > budget:
        return None
    lo, hi = low, low * 2
    while hi < high and size(hi) <= budget:
        lo, hi = hi, hi * 2
    hi = min(hi, high)
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if size(mid) <= budget:
            lo = mid
        else:
            hi = mid
    # Margin for longer needles and multi-turn fixtures than the probe.
    return max(low, int(lo * 0.97))


def estimate(payload):
    """Rough character-based count when no tokenizer endpoint exists. Recorded as ``estimated``."""
    return sum(len(m["content"]) for m in payload["messages"]) // 3 + 8 * len(payload["messages"])


OVERFLOW = re.compile(r"(context|n_ctx|prompt)[^.]{0,60}(exceed|too long|too many|larger than)|"
                      r"(exceed|too long|too many|larger than)[^.]{0,60}(context|n_ctx|prompt)|"
                      r"maximum (context|prompt) (length|size|window)", re.IGNORECASE)


def unsupported(fixture, lang, target, depth, backend, *, max_context, context_source, reserve, label=""):
    """Row for a target that calibration could not fit: reported, never sent, never counted as wrong."""
    return {"suite": SUITE, "version": VERSION, "suite_sha256": SUITE_SHA256, "fixture": fixture.id,
            "kind": fixture.kind, "lang": lang,
            "target": target, "units": None, "depth": depth if fixture.sweep else "spread", "positions": [],
            "seed": None, "model": backend.model, "label": label, "settings": backend.settings,
            "max_context": max_context, "context_source": context_source, "reserve": reserve,
            "variant_sha256": None, "prompt_tokens_counted": None, "count_method": None, "truncated": False,
            "category": "unsupported", "reasons": ["calibration_no_fit"], "diagnostics": {}}


def attempt(variant, backend, *, target, max_context, context_source, reserve, label=""):
    row = {"suite": SUITE, "version": VERSION, "suite_sha256": SUITE_SHA256, "fixture": variant.fixture.id, "kind": variant.fixture.kind,
           "lang": variant.lang, "target": target, "units": variant.units, "depth": variant.depth,
           "positions": variant.positions, "seed": variant.seed, "model": backend.model, "label": label,
           "settings": backend.settings, "max_context": max_context, "context_source": context_source,
           "reserve": reserve, "variant_sha256": variant_sha256(variant, backend.settings)}
    counted, method = backend.tokens({"messages": variant.messages})
    if counted is None:
        # No tokenizer endpoint: a character estimate still guards the window, and is recorded as such.
        counted, method = estimate({"messages": variant.messages}), "estimated"
    row.update(prompt_tokens_counted=counted, count_method=method, truncated=False)
    if counted is not None and max_context is not None and counted + reserve > max_context:
        # Never sent: the logical input does not fit this configuration.
        return dict(row, category="unsupported", reasons=["context_window"], diagnostics={})
    try:
        response, seconds = backend.chat({"messages": variant.messages})
        message, finish = message_of(response)
    except Rejected as exc:
        if OVERFLOW.search(str(exc)):
            return dict(row, category="context_limit", reasons=["rejected_too_long"],
                        diagnostics={"error": str(exc)[:300]})
        return dict(row, category="infrastructure", reasons=["rejected"], diagnostics={"error": str(exc)[:300]})
    except Infrastructure as exc:
        return dict(row, category="infrastructure", reasons=["infrastructure"], diagnostics={"error": str(exc)[:300]})
    used = usage(response)
    graded = grade(variant, message.get("content"), finish)
    served = used.get("prompt_tokens")
    if method != "estimated" and served is not None and served < counted * 0.95:
        # The server read less than we sent: silent truncation, never a retrieval failure.
        row["truncated"] = True
        if graded["category"] != "pass":
            graded["category"], graded["reasons"] = "context_limit", ["silent_truncation"]
    return dict(row, **graded, finish=finish, usage=used, seconds=seconds, raw=(message.get("content") or "")[:20000])


def plan(units_by_target, langs=LANGS, fixtures=FIXTURES, depths=DEPTHS, seed=17):
    """Every variant as ``(target, lang, fixture, depth, variant)``. ``variant`` is None when calibration found
    no fit, so the target is still reported. Language order alternates between fixtures."""
    for target, units_by_lang in units_by_target.items():
        for n, fixture in enumerate(fixtures):
            for depth in (depths if fixture.sweep else (None,)):
                for lang in (langs if n % 2 == 0 else langs[::-1]):
                    units = units_by_lang.get(lang)
                    yield target, lang, fixture, depth, make(fixture, lang, units, depth, seed) if units else None


PUBLIC = ("suite", "version", "suite_sha256", "fixture", "kind", "lang", "target", "units", "depth", "positions", "seed", "model",
          "label", "settings", "max_context", "context_source", "reserve", "variant_sha256", "prompt_tokens_counted",
          "count_method", "truncated", "category", "reasons", "finish", "usage", "seconds")


def public(row):
    return {k: row[k] for k in PUBLIC if k in row}


def report(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[canonical([r["model"], r.get("label", ""), r["settings"], r["lang"]])].append(r)
    out = [f"# Contexto largo (suite {SUITE} v{VERSION})", "",
           "Cada idioma es una dimensión del protocolo y se informa por separado. «No soportado» significa que la "
           "entrada no cabe en la ventana declarada menos la reserva de salida: no se envía ni cuenta como error. "
           "Los fallos se atribuyen en este orden: límite de contexto, formato, instrucción, recuperación y cálculo."]
    for key in sorted(groups):
        group = groups[key]
        first = group[0]
        seen = Counter((r["fixture"], r["target"], str(r["depth"])) for r in group)
        if any(n > 1 for n in seen.values()):
            raise ValueError("duplicate attempts in one configuration")
        out += ["", f"## {first['model']} {first.get('label', '')} · {first['lang']}".replace("  ", " "), "",
                f"Ventana: {first['max_context']} ({first['context_source']}) · reserva de salida: {first['reserve']} · "
                f"ajustes: {canonical(first['settings'])}", "",
                "| Objetivo | Unidades | Tokens contados (mín.–máx.) | Método | Truncados | Puntuados | Aciertos | "
                + " | ".join(FAILURES[1:]) + " |", "|---:|---:|---|---|---:|---:|---:|" + "---:|" * (len(FAILURES) - 1)]
        for target in sorted({r["target"] for r in group}):
            cell = [r for r in group if r["target"] == target]
            counts = Counter(r["category"] for r in cell)
            tokens = [r["prompt_tokens_counted"] for r in cell if r.get("prompt_tokens_counted")]
            scored = len(cell) - counts["unsupported"] - counts["infrastructure"]
            methods = ", ".join(sorted({str(r.get("count_method")) for r in cell}))
            truncated = sum(bool(r.get("truncated")) for r in cell)
            out.append(f"| {target} | {cell[0]['units'] or '—'} | {min(tokens) if tokens else '—'}–"
                       f"{max(tokens) if tokens else '—'} | {methods} | {truncated} | {scored} | "
                       f"{rate(counts['pass'], scored)} | "
                       + " | ".join(str(counts[c]) for c in FAILURES[1:]) + " |")
        out += ["", "### Por tipo y longitud", "", "| Tipo | " + " | ".join(
            str(t) for t in sorted({r["target"] for r in group})) + " |",
            "|---|" + "---:|" * len({r["target"] for r in group})]
        for kind in dict.fromkeys(f.kind for f in FIXTURES):
            cells = []
            for target in sorted({r["target"] for r in group}):
                cell = [r for r in group if r["kind"] == kind and r["target"] == target and
                        r["category"] not in ("unsupported", "infrastructure")]
                cells.append(rate(sum(r["category"] == "pass" for r in cell), len(cell)))
            out.append(f"| {kind} | " + " | ".join(cells) + " |")
        sweeps = [r for r in group if r["depth"] != "spread" and r["category"] not in ("unsupported", "infrastructure")]
        if sweeps:
            out += ["", "### Barrido de posición (aguja principal)", "", "| Profundidad | " + " | ".join(
                str(t) for t in sorted({r["target"] for r in sweeps})) + " |",
                "|---:|" + "---:|" * len({r["target"] for r in sweeps})]
            for depth in sorted({r["depth"] for r in sweeps}):
                cells = []
                for target in sorted({r["target"] for r in sweeps}):
                    cell = [r for r in sweeps if r["depth"] == depth and r["target"] == target]
                    cells.append(rate(sum(r["category"] == "pass" for r in cell), len(cell)))
                out.append(f"| {depth} | " + " | ".join(cells) + " |")
        missed = [r for r in group if r["category"] == "instruction"]
        if missed:
            right = sum(r.get("diagnostics", {}).get("content") == "pass" for r in missed)
            out += ["", f"Fallos de instrucción con el contenido correcto: {right}/{len(missed)}."]
        tolerant = [r for r in group if r["category"] == "format" and "tolerant" in r.get("diagnostics", {})]
        if tolerant:
            hits = sum(r["diagnostics"]["tolerant"]["category"] == "pass" for r in tolerant)
            out += ["", f"Fallos de formato con contenido correcto tras una extracción tolerante (solo diagnóstico): "
                        f"{hits}/{len(tolerant)}."]
    return "\n".join(out) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m benchmancer.longctx", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    cal = sub.add_parser("calibrate", help="Filler units per language and target with one tokenizer")
    cal.add_argument("--url", required=True)
    cal.add_argument("--model", required=True)
    cal.add_argument("--targets", type=int, nargs="+", help="Default: every standard target above the reserve")
    cal.add_argument("--reserve", type=int, default=4096)
    cal.add_argument("--out", required=True, help="New JSON file with the units")
    go = sub.add_parser("run", help="Run the variants against a Chat Completions server")
    go.add_argument("--url", required=True)
    go.add_argument("--model", required=True)
    go.add_argument("--label", default="")
    go.add_argument("--units", required=True, help="Calibration JSON shared across models")
    go.add_argument("--targets", type=int, nargs="+")
    go.add_argument("--langs", nargs="+", choices=LANGS, default=list(LANGS))
    go.add_argument("--only", nargs="+", choices=BY_ID)
    go.add_argument("--depths", type=float, nargs="+", default=list(DEPTHS))
    go.add_argument("--max-context", type=int, help="Declared context window; default: the server's /props")
    go.add_argument("--max-tokens", type=int, default=4096, help="Output reserve, also sent as max_tokens")
    go.add_argument("--effort", default="default")
    go.add_argument("--out", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("runs", nargs="+")
    args = parser.parse_args(argv)
    if args.command == "report":
        sys.stdout.write(report([r for p in args.runs for r in read_rows(p, SUITE, VERSION)]))
        return 0
    if args.command == "calibrate":
        backend = Backend(args.url, args.model, {})
        _, method = backend.tokens({"messages": [{"role": "user", "content": "hola"}]})
        count = (lambda payload: backend.tokens(payload)[0]) if method else estimate
        if args.targets is None:
            args.targets = [t for t in TARGETS if t > args.reserve]
        if any(t <= args.reserve for t in args.targets):
            parser.error("every target must exceed the reserve")
        units = {str(t): {lang: calibrate(count, lang, t, args.reserve) for lang in LANGS} for t in args.targets}
        data = {"suite": SUITE, "version": VERSION, "model": args.model, "count_method": method or "estimated",
                "reserve": args.reserve, "units": units}
        with open(args.out, "x", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True)
            out.write("\n")
        print(json.dumps(data["units"]))
        return 0
    calibration = json.loads(open(args.units, encoding="utf-8").read())
    if calibration.get("suite") != SUITE or calibration.get("version") != VERSION:
        parser.error("calibration file from another suite or version")
    settings = {"temperature": 0, "max_tokens": args.max_tokens}
    if args.effort != "default":
        settings["reasoning_effort"] = args.effort
    backend = Backend(args.url, args.model, settings, timeout=1800)
    max_context, source = (args.max_context, "declared") if args.max_context else backend.context_limit()
    targets = args.targets or [int(t) for t in calibration["units"]]
    units = {t: {lang: calibration["units"][str(t)][lang] for lang in args.langs} for t in targets}
    fixtures = tuple(f for f in FIXTURES if not args.only or f.id in args.only)
    if calibration.get("reserve") != args.max_tokens:
        parser.error(f"--max-tokens must equal the calibration reserve ({calibration.get('reserve')})")
    context = dict(max_context=max_context, context_source=source, reserve=args.max_tokens, label=args.label)
    rows = (attempt(v, backend, target=t, **context) if v else unsupported(f, lang, t, d, backend, **context)
            for t, lang, f, d, v in plan(units, tuple(args.langs), fixtures, tuple(args.depths)))
    errors = 0
    for row in write_rows(args.out, rows):
        print(row["fixture"], row["lang"], row["target"], row["depth"], row["category"],
              row.get("prompt_tokens_counted"), row.get("seconds", "-"), flush=True)
        errors += row["category"] == "infrastructure"
        if errors >= 3:
            print("three infrastructure errors, stopping", file=sys.stderr)
            return 2
    return 0



SUITE_SHA256 = suite_digest()

if __name__ == "__main__":
    raise SystemExit(main())
