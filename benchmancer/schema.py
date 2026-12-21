"""A small, strict JSON Schema validator for the opt-in suites.

Only the keywords listed in ``KEYWORDS`` are understood. A schema that uses any
other keyword is rejected instead of being silently ignored, so a fixture can
never claim a constraint the validator does not check. Validation never
modifies, coerces or repairs the instance.
"""

import functools
import math
import re

KEYWORDS = {
    "type", "properties", "required", "additionalProperties", "items", "minItems",
    "maxItems", "uniqueItems", "enum", "const", "minimum", "maximum", "minLength",
    "maxLength", "pattern", "description", "title",
}
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def _is(value, kind):
    # Booleans are never numbers. 2.0 is an integer, as in the JSON Schema specification.
    if kind == "null":
        return value is None
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return (isinstance(value, int) and not isinstance(value, bool)) or (
            isinstance(value, float) and math.isfinite(value) and value.is_integer())
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if kind == "string":
        return isinstance(value, str)
    if kind == "array":
        return isinstance(value, list)
    return isinstance(value, dict)


def _equal(a, b):
    """JSON equality: 1 == 1.0 but True != 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    return a == b


@functools.lru_cache(maxsize=256)
def pattern(source):
    """ECMA-262-like semantics for the patterns used here: ASCII classes and ``$`` only at the true end."""
    if re.search(r"\[[^\]]*\$", source):
        raise ValueError("'$' inside a character class is not supported")
    return re.compile(re.sub(r"(?<!\\)\$", r"\\Z", source), re.ASCII)


def check_schema(schema, path="$"):
    """Raise ValueError if the schema uses anything this validator cannot enforce."""
    if not isinstance(schema, dict):
        raise ValueError(f"{path}: schema must be an object")
    unknown = schema.keys() - KEYWORDS
    if unknown:
        raise ValueError(f"{path}: unsupported keywords {sorted(unknown)}")
    kinds = schema.get("type")
    for kind in kinds if isinstance(kinds, list) else [kinds] if kinds else []:
        if kind not in TYPES:
            raise ValueError(f"{path}: unknown type {kind!r}")
    for name, sub in schema.get("properties", {}).items():
        check_schema(sub, f"{path}.{name}")
    if "items" in schema:
        check_schema(schema["items"], f"{path}[]")
    if not isinstance(schema.get("additionalProperties", False), bool):
        raise ValueError(f"{path}: additionalProperties must be a boolean")
    if set(schema.get("required", ())) - schema.get("properties", {}).keys():
        raise ValueError(f"{path}: required names an undeclared property")
    if "pattern" in schema:
        pattern(schema["pattern"])
    return schema


def errors(value, schema, path="$"):
    """Every violation as ``(path, keyword)``, in document order. Empty means valid."""
    found = []
    kinds = schema.get("type")
    if kinds is not None:
        options = kinds if isinstance(kinds, list) else [kinds]
        if not any(_is(value, kind) for kind in options):
            return [(path, "type")]
    if "const" in schema and not _equal(value, schema["const"]):
        found.append((path, "const"))
    if "enum" in schema and not any(_equal(value, option) for option in schema["enum"]):
        found.append((path, "enum"))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            found.append((path, "minLength"))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            found.append((path, "maxLength"))
        if "pattern" in schema and not pattern(schema["pattern"]).search(value):
            found.append((path, "pattern"))
    if _is(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            found.append((path, "minimum"))
        if "maximum" in schema and value > schema["maximum"]:
            found.append((path, "maximum"))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            found.append((path, "minItems"))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            found.append((path, "maxItems"))
        if schema.get("uniqueItems") and any(
                _equal(a, b) for i, a in enumerate(value) for b in value[i + 1:]):
            found.append((path, "uniqueItems"))
        if "items" in schema:
            for i, item in enumerate(value):
                found += errors(item, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", ()):
            if name not in value:
                found.append((f"{path}.{name}", "required"))
        for name, item in value.items():
            if name in properties:
                found += errors(item, properties[name], f"{path}.{name}")
            elif schema.get("additionalProperties") is False:
                found.append((f"{path}.{name}", "additionalProperties"))
    return found
