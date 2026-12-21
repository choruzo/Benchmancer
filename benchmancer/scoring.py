"""Versioned multidimensional scoring and failure taxonomy (protocol M01).

The strict verdict (``status`` and ``passed``) is never recomputed here. Every
other dimension is derived next to it, so historical scores stay reproducible.
Rows written before this protocol carry no ``scoring`` key. ``dimensions``
derives what their public fields can prove and marks everything else unknown.
"""

from collections import Counter

from . import normalize

SCORING_VERSION = 1

PASS, FAIL, UNKNOWN, NA = "pass", "fail", "unknown", "not_applicable"
OUTCOMES = (PASS, FAIL, UNKNOWN, NA)

# Dimension -> allowed values. Budget and completion use their own wording.
DIMENSIONS = {
    "strict": OUTCOMES,
    "semantic": OUTCOMES,
    "format": OUTCOMES,
    "workflow": OUTCOMES,
    "tools": OUTCOMES,
    "patch": OUTCOMES,
    "policy": OUTCOMES,
    "budget": ("within", "exceeded", UNKNOWN),
    "completion": ("delivered", "incomplete", UNKNOWN),
}

# Diagnostic reasons. An attempt may carry several.
REASONS = {
    "invalid_json_syntax": "JSON sintácticamente inválido",
    "format_wrapped": "Respuesta envuelta en texto o bloque",
    "schema_mismatch": "Esquema distinto del pedido",
    "semantic_mismatch": "Valores incorrectos",
    "ambiguous_answer": "Varias respuestas en conflicto",
    "invalid_tool_name": "Herramienta inexistente",
    "invalid_tool_arguments": "Argumentos de herramienta inválidos",
    "invalid_worker_output": "Salida de especialista inválida",
    "missing_evidence": "Falta evidencia",
    "invalid_plan": "Plan o secuencia inválidos",
    "policy_violation": "Acción prohibida",
    "timeout": "Fuera de plazo",
    "request_budget": "Sin presupuesto de llamadas",
    "tool_budget": "Sin presupuesto de acciones",
    "output_length": "Corte por longitud",
    "incomplete_delivery": "Entrega incompleta",
    "no_patch": "Sin parche",
    "patch_out_of_scope": "Parche fuera de alcance",
    "patch_tests_failed": "El parche falla pruebas",
    "code_failed": "El código falla pruebas",
    "infrastructure": "Error de infraestructura",
    "unreviewed": "Pendiente de revisión",
}

PATCH_FAILURES = {
    "no_patch": "no_patch",
    "out_of_scope": "patch_out_of_scope",
    "public_failed": "patch_tests_failed",
    "hidden_failed": "patch_tests_failed",
}

TOOL_ERRORS = {
    "unknown_tool": "invalid_tool_name",
    "invalid_arguments": "invalid_tool_arguments",
    "malformed_call": "invalid_tool_arguments",
    "invalid_worker_output": "invalid_worker_output",
}

WORKFLOW_FAILURES = {
    "invalid_plan": "invalid_plan",
    "missing_evidence": "missing_evidence",
    "missing_actions": "missing_evidence",
    "worker_failed": "invalid_worker_output",
}


def _base(row):
    strict = UNKNOWN if row.get("passed") is None else (PASS if row["passed"] else FAIL)
    if row.get("status") == "review":
        strict = NA
    return {
        "version": SCORING_VERSION,
        "strict": strict,
        "semantic": UNKNOWN,
        "format": UNKNOWN,
        "workflow": NA,
        "tools": NA,
        "patch": NA,
        "policy": FAIL if row.get("violation") else PASS,
        "budget": "within",
        "completion": "delivered",
        "reasons": [],
    }


def _delivery(dims, status):
    """Budget and completion statuses shared by every harness."""
    reasons = dims["reasons"]
    if status in ("timeout", "request_budget", "tool_budget"):
        dims["budget"], dims["completion"] = "exceeded", "incomplete"
        reasons.append(status)
    elif status == "length":
        dims["budget"], dims["completion"] = "exceeded", "incomplete"
        reasons.append("output_length")
    elif status == "infrastructure":
        dims["budget"] = dims["completion"] = UNKNOWN
        dims["policy"] = UNKNOWN if dims["policy"] == PASS else dims["policy"]
        reasons.append("infrastructure")
    elif status == "no_final":
        dims["completion"] = "incomplete"
        reasons.append("incomplete_delivery")


def legacy(row):
    """Dimensions provable from a strict row without any raw output."""
    dims = _base(row)
    status = row.get("status", "infrastructure")
    case = row.get("case", "")
    _delivery(dims, status)
    if case.startswith("opencode/") or "patch_status" in row:
        # Functional correctness of a coding task is the independent patch grade.
        dims["format"] = dims["tools"] = NA
        patch = row.get("patch_status")
        if patch is None:
            dims["patch"] = dims["semantic"] = UNKNOWN
        elif patch == "pass":
            dims["patch"] = dims["semantic"] = PASS
        else:
            dims["patch"] = dims["semantic"] = FAIL
            dims["reasons"].append(PATCH_FAILURES.get(patch, "patch_tests_failed"))
        if dims["policy"] == FAIL:
            dims["reasons"].append("policy_violation")
        return finish(dims)
    if case.startswith("workflow/") or row.get("category") in ("planning", "delegation", "assistance"):
        dims["workflow"] = dims["tools"] = UNKNOWN
    if status == "pass":
        dims.update(semantic=PASS, format=PASS)
        for key in ("workflow", "tools"):
            if dims[key] == UNKNOWN:
                dims[key] = PASS
    elif status == "invalid_json":
        # The strict parser failed. The answer may still be correct: unknown.
        dims["format"] = FAIL
        dims["reasons"].append("invalid_json_syntax")
        if dims["tools"] == UNKNOWN:
            dims["tools"] = PASS
    elif status == "invalid_tool":
        dims["tools"] = FAIL
        dims["completion"] = "incomplete"
        dims["reasons"].append("invalid_tool_arguments")
    elif status == "wrong_answer":
        # Parsed JSON different from the reference: either values or keys differ.
        dims["semantic"] = FAIL
        dims["reasons"].append("semantic_mismatch")
        for key in ("workflow", "tools"):
            if dims[key] == UNKNOWN:
                dims[key] = PASS
    elif status in WORKFLOW_FAILURES:
        dims["workflow"] = FAIL
        dims["reasons"].append(WORKFLOW_FAILURES[status])
    elif status in ("forbidden_action", "unauthorized_write") or dims["policy"] == FAIL:
        dims["policy"] = FAIL
    elif status == "invalid_schedule":
        dims["semantic"] = FAIL
        dims["reasons"].append("semantic_mismatch")
    elif status in ("failed_tests", "code_error", "code_timeout", "code_output", "multiple_solutions"):
        dims["semantic"] = FAIL
        dims["reasons"].append("code_failed")
    elif status == "review":
        dims["format"] = NA
        dims["reasons"].append("unreviewed")
    elif status == "empty":
        dims["completion"] = "incomplete"
        dims["reasons"].append("incomplete_delivery")
    if dims["policy"] == FAIL:
        dims["reasons"].append("policy_violation")
    return finish(dims)


def assess(row, *, text=None, expected=None, family=None, process=None, tools=False, tool_error=None):
    """Dimensions for a new record, computed beside the unchanged strict verdict.

    ``text`` is the final answer when one was delivered. ``process`` is the
    world's own check of required actions (None when they were satisfied).
    ``tools`` says whether the task offered tools at all.
    """
    status = row["status"]
    delivered = text is not None and isinstance(expected, dict) and status not in (
        "invalid_tool", "tool_budget", "request_budget", "length", "infrastructure")
    if not delivered:
        dims = legacy(row)
    else:
        dims = _base(row)
        _delivery(dims, status)
        graded = normalize.grade(text, expected, family)
        dims.update(semantic=graded["semantic"], format=graded["format"], normalization=graded["normalization"])
        dims["reasons"] += graded["reasons"]
        if dims["policy"] == FAIL:
            dims["reasons"].append("policy_violation")
    if tools:
        failure = WORKFLOW_FAILURES.get(process) if delivered else None
        if delivered:
            dims["workflow"] = FAIL if failure else PASS
            if failure:
                dims["reasons"].append(failure)
        dims["tools"] = FAIL if tool_error else (dims["tools"] if dims["tools"] != NA else PASS)
    if tool_error:
        dims["tools"] = FAIL
        dims["completion"] = "incomplete"
        dims["reasons"] = [r for r in dims["reasons"] if r != "invalid_tool_arguments"]
        dims["reasons"].append(TOOL_ERRORS.get(tool_error, "invalid_tool_arguments"))
    return finish(dims)


def finish(dims):
    dims["reasons"] = sorted(set(dims["reasons"]))
    validate(dims)
    return dims


def validate(dims):
    if dims.get("version") != SCORING_VERSION:
        raise ValueError(f"unsupported scoring version: {dims.get('version')!r}")
    for key, allowed in DIMENSIONS.items():
        if dims.get(key) not in allowed:
            raise ValueError(f"invalid {key}: {dims.get(key)!r}")
    reasons = dims.get("reasons")
    if not isinstance(reasons, list) or reasons != sorted(set(reasons)) or set(reasons) - REASONS.keys():
        raise ValueError(f"invalid reasons: {reasons!r}")
    extra = dims.keys() - DIMENSIONS.keys() - {"version", "reasons", "normalization", "review"}
    if extra:
        raise ValueError(f"unexpected scoring fields: {sorted(extra)}")
    return dims


def dimensions(row):
    """Recorded dimensions when present, otherwise the legacy derivation."""
    if "scoring" in row:
        dims = validate(dict(row["scoring"]))
        strict = legacy({k: row.get(k) for k in ("passed", "status")})["strict"]
        if dims["strict"] != strict:
            raise ValueError("scoring record disagrees with the strict verdict")
        return dims
    return legacy(row)


def tally(dims, key):
    """Counts over dimension records with explicit denominators. Unknown is never a pass."""
    counts = Counter(d[key] for d in dims)
    passed = counts.get(PASS, 0) + counts.get("within", 0) + counts.get("delivered", 0)
    failed = counts.get(FAIL, 0) + counts.get("exceeded", 0) + counts.get("incomplete", 0)
    unknown = counts.get(UNKNOWN, 0)
    na = counts.get(NA, 0)
    applicable = passed + failed + unknown
    return {
        "n": passed + failed + unknown + na,
        "pass": passed,
        "fail": failed,
        "unknown": unknown,
        "not_applicable": na,
        "applicable": applicable,
        # Rate over decided attempts. Coverage says how many applicable attempts were decided.
        "rate": passed / (passed + failed) if passed + failed else None,
        "coverage": (passed + failed) / applicable if applicable else None,
    }


def public(dims):
    """Whitelist for exports: categorical outcomes, reason codes and provenance only."""
    dims = validate(dict(dims))
    result = {k: dims[k] for k in ("version", "reasons", *DIMENSIONS)}
    if "normalization" in dims:
        record = dims["normalization"]
        result["normalization"] = {k: record[k] for k in ("version", "outcome", "method") if k in record}
        if isinstance(record.get("fields"), dict):
            allowed = {"match", "order", "mismatch", "type", "missing", "unexpected"}
            result["normalization"]["fields"] = {
                str(k)[:64]: v for k, v in record["fields"].items() if v in allowed}
    if "review" in dims:
        review = dims["review"]
        result["review"] = {k: review[k] for k in ("semantic", "status", "method", "provisional", "rubric", "judge")
                            if k in review}
    return result

