"""Deterministic format normalization and field-level semantic grading (protocol M02).

The strict parser stays the authority for ``status``. This module only answers a
separate question: did the response contain one unambiguous JSON object, and do
its fields carry the reference values? It never repairs values, never infers a
missing field, never chooses among candidates by closeness to the reference and
never sees the reference while extracting.
"""

import json
import re

from .cases import unbox

NORMALIZATION_VERSION = 1
MAX_INPUT = 65536
MAX_DEPTH = 32
MAX_CANDIDATES = 8

# Fields whose order carries no meaning for the task. Order is still a format
# requirement when the prompt asks for sorted lists, so a mismatch in order is
# recorded as a format finding, never silently accepted as strict.
UNORDERED = {
    "delegation": frozenset({"funciones", "pruebas"}),
    "assistance": frozenset({"pruebas"}),
}

FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_-]*)[ \t]*\n(.*?)```", re.DOTALL)


class Unsafe(ValueError):
    pass


def _pairs(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise Unsafe("duplicate_keys")
    return dict(pairs)


def _constant(name):
    raise Unsafe("non_finite_number")


def _depth(value, level=0):
    if level > MAX_DEPTH:
        raise Unsafe("too_deep")
    if isinstance(value, dict):
        for item in value.values():
            _depth(item, level + 1)
    elif isinstance(value, list):
        for item in value:
            _depth(item, level + 1)


DECODER = json.JSONDecoder(object_pairs_hook=_pairs, parse_constant=_constant)


def _load(text):
    """Parse one complete JSON document with duplicate-key and depth checks."""
    value, end = DECODER.raw_decode(text, 0)
    if text[end:].strip():
        raise ValueError("trailing data")
    _depth(value)
    return value


def strict(text):
    """The historical parser, unchanged: unbox, then json.loads."""
    try:
        return True, json.loads(unbox(text))
    except (ValueError, RecursionError):
        return False, None


def extract(text):
    """Return (outcome, method, value). Outcome is ``ok`` or an explicit failure.

    Methods, tried in order: ``strict`` (the historical path), ``fenced`` (every
    fenced block must parse and agree) and ``embedded`` (one object in prose).
    """
    if not isinstance(text, str):
        return "no_text", None, None
    if len(text) > MAX_INPUT:
        return "too_large", None, None
    body = text.strip()
    if not body:
        return "empty", None, None
    try:
        value = _load(unbox(body))
        return ("ok" if isinstance(value, dict) else "not_object"), "strict", value
    except Unsafe as exc:
        return str(exc), "strict", None
    except RecursionError:
        return "too_deep", "strict", None
    except ValueError:
        pass
    blocks = FENCE.findall(body)
    if blocks:
        if len(blocks) > MAX_CANDIDATES:
            return "too_many_candidates", "fenced", None
        values = []
        for tag, block in blocks:
            if tag.lower() not in ("", "json"):
                continue
            try:
                values.append(_load(block.strip()))
            except Unsafe as exc:
                return str(exc), "fenced", None
            except (ValueError, RecursionError):
                return "malformed", "fenced", None
        # An object outside the fences is another candidate, never ignored.
        outside, _, value = _embedded(FENCE.sub("\n", body))
        if outside == "ok":
            values.append(value)
        elif outside != "no_json":
            return outside, "fenced", None
        return _single(values, "fenced")
    return _embedded(body)


def _embedded(body):
    # Decode only at top-level openings. A failed opening stops the scan, so a
    # truncated object never yields one of its nested objects as the answer.
    values = []
    position = body.find("{")
    if position < 0:
        return "no_json", None, None
    while position >= 0:
        if len(values) >= MAX_CANDIDATES:
            return "too_many_candidates", "embedded", None
        try:
            value, end = DECODER.raw_decode(body, position)
            _depth(value)
        except Unsafe as exc:
            return str(exc), "embedded", None
        except (ValueError, RecursionError):
            return "malformed", "embedded", None
        values.append(value)
        position = body.find("{", end)
    return _single(values, "embedded")


def _single(values, method):
    objects = [v for v in values if isinstance(v, dict)]
    if not objects:
        return ("not_object" if values else "no_json"), method, None
    distinct = {json.dumps(v, sort_keys=True) for v in objects}
    if len(distinct) > 1:
        return "ambiguous", method, None
    return "ok", method, objects[0]


def same(a, b):
    """Strict equality: bool, int and float are different types."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def _multiset(a, b):
    if not isinstance(a, list) or not isinstance(b, list) or len(a) != len(b):
        return False
    key = lambda v: json.dumps(v, sort_keys=True)  # noqa: E731
    return sorted(map(key, a)) == sorted(map(key, b)) and all(
        any(same(x, y) for y in b) for x in a
    )


def fields(answer, expected, unordered=frozenset()):
    """Field findings: match, order, mismatch, type, missing or unexpected."""
    findings = {}
    for key, reference in expected.items():
        if key not in answer:
            findings[key] = "missing"
        elif same(answer[key], reference):
            findings[key] = "match"
        elif key in unordered and _multiset(answer[key], reference):
            findings[key] = "order"
        elif type(answer[key]) is not type(reference):
            findings[key] = "type"
        else:
            findings[key] = "mismatch"
    for key in answer.keys() - expected.keys():
        findings[key] = "unexpected"
    return dict(sorted(findings.items()))


def grade(text, expected, family=None):
    """Semantic and format outcomes for a structured answer.

    ``expected`` is used only after extraction has finished.
    """
    parsed, _ = strict(text)
    outcome, method, value = extract(text)
    record = {"version": NORMALIZATION_VERSION, "outcome": outcome, "method": method}
    reasons = []
    if outcome != "ok":
        # Conflicting objects or a non-object are delivered answers that cannot be
        # credited. Anything unreadable leaves the semantics unknown.
        semantic, reason = {
            "ambiguous": ("fail", "ambiguous_answer"),
            "not_object": ("fail", "schema_mismatch"),
        }.get(outcome, ("unknown", "invalid_json_syntax"))
        return {"semantic": semantic, "format": "fail", "normalization": record, "reasons": [reason]}
    if not isinstance(expected, dict):
        raise TypeError("field grading needs an object reference")
    found = fields(value, expected, UNORDERED.get(family, frozenset()))
    record["fields"] = found
    values = [f for k, f in found.items() if k in expected]
    semantic = "pass" if all(f in ("match", "order") for f in values) else "fail"
    # Wrong values are a semantic matter. Keys, JSON types and required order are format.
    exact_schema = all(f in ("match", "mismatch") for f in found.values())
    form = "pass" if parsed and method == "strict" and exact_schema else "fail"
    if semantic == "fail":
        reasons.append("semantic_mismatch")
    if not exact_schema:
        reasons.append("schema_mismatch")
    if not parsed or method != "strict":
        reasons.append("format_wrapped" if method in ("fenced", "embedded") else "invalid_json_syntax")
    return {"semantic": semantic, "format": form, "normalization": record, "reasons": sorted(set(reasons))}
