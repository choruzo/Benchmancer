"""Retrospective multidimensional audit of a published matrix (protocol M04).

``classify`` runs where the private run directories still exist. It replays each
retained workflow trace through the unchanged grading loop with the recorded
model responses, asserts that the strict verdict is reproduced and stores only
categorical outcomes and digests in a public sidecar, ``scoring.json``. Coding
tasks need no replay: their patch grade is already a recorded field. Missing
evidence stays unknown.

``report`` is deterministic for the same exports and sidecars, so CI can
rebuild the derived report without private data. The original scores and
report are inputs only and are never rewritten.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from . import normalize, scoring
from .__main__ import run_case
from .cases import Case
from .matrix import EFFORTS, PROJECTS, read_rows
from .matrix_report import CATEGORIES
from .telemetry import fingerprint, scored

AUDIT_VERSION = 1
SIDECAR = "scoring.json"


class Replay:
    """A chat function that returns the recorded responses in order."""

    def __init__(self, trace):
        self.trace = list(trace)
        self.position = 0

    def __call__(self, payload):
        if self.position >= len(self.trace):
            raise RuntimeError("replay requested more responses than were recorded")
        turn = self.trace[self.position]
        self.position += 1
        message = {"content": turn.get("content")}
        if turn.get("tools"):
            message["tool_calls"] = turn["tools"]
        return {"choices": [{"message": message, "finish_reason": turn.get("finish")}], "usage": turn.get("usage")}


def replay_workflow(name, private, attempt):
    """Regrade a workflow attempt from its retained trace and evidence."""
    from .workflows import Workflow

    info = json.loads((attempt / "evidence.json").read_text())
    world = Workflow(PROJECTS[name], info)
    chat = Replay(private["trace"])
    result = run_case(Case("workflow/" + name, world.prompt), 0, chat, world=world, req=world.request())
    if result["status"] != private["status"] or chat.position != len(chat.trace):
        raise ValueError(f"{name}: replay did not reproduce the strict verdict")
    return result["scoring"]


def classify(public_dir, private_dir):
    rows = scored(public_dir)
    attempts = {}
    for key, row in sorted(rows.items()):
        effort, name = key.split("/")
        result = private_dir / effort / name / "result.json" if private_dir else None
        if result is None or not result.is_file():
            dims, evidence, digest = scoring.legacy(row), "public_only", None
        else:
            raw = result.read_bytes()
            private = json.loads(raw)
            for field in ("fixture_sha256", "status", "passed", "model", "label"):
                if private[field] != row[field]:
                    raise ValueError(f"{key}: private record differs from the published score")
            digest = hashlib.sha256(raw).hexdigest()
            evidence = "retained"
            attempt = private_dir / private["artifacts"] if private.get("artifacts") else None
            if row["case"].startswith("workflow/"):
                if attempt is None or not (attempt / "evidence.json").is_file():
                    dims, evidence = scoring.legacy(row), "trace_without_evidence"
                else:
                    dims = replay_workflow(name, private, attempt)
            else:
                dims = scoring.legacy(private)
        if dims["strict"] != scoring.legacy(row)["strict"]:
            raise ValueError(f"{key}: strict verdict changed")
        attempts[key] = {**dims, "evidence": evidence, **({"record_sha256": digest} if digest else {})}
    return {
        "version": AUDIT_VERSION,
        "scoring_version": scoring.SCORING_VERSION,
        "normalization_version": normalize.NORMALIZATION_VERSION,
        "derived_from": "scores.jsonl",
        "run_sha256": fingerprint(rows),
        "scores_sha256": hashlib.sha256((public_dir / "scores.jsonl").read_bytes()).hexdigest(),
        "attempts": attempts,
    }


def overlay(directory):
    """Validated sidecar for a public export, or None when absent."""
    path = directory / SIDECAR
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    rows = scored(directory)
    digest = hashlib.sha256((directory / "scores.jsonl").read_bytes()).hexdigest()
    if (data.get("version") != AUDIT_VERSION or data.get("run_sha256") != fingerprint(rows)
            or data.get("scores_sha256") != digest):
        raise ValueError(f"{path}: scoring sidecar does not match scores")
    if data["attempts"].keys() != rows.keys():
        raise ValueError(f"{path}: scoring sidecar does not cover every scored attempt")
    for key, record in data["attempts"].items():
        dims = {k: v for k, v in record.items() if k not in ("evidence", "record_sha256")}
        scoring.validate(dims)
        if record["evidence"] not in ("retained", "public_only", "trace_without_evidence"):
            raise ValueError(f"{key}: invalid evidence marker")
        if dims["strict"] != scoring.legacy(rows[key])["strict"]:
            raise ValueError(f"{key}: sidecar changes the strict verdict")
    return data


def dims_for(directory):
    """Per-attempt dimensions: recorded, audited or derived from public fields."""
    data = overlay(directory)
    result = {}
    for (name, effort), row in read_rows(directory).items():
        key = f"{effort}/{name}"
        if "scoring" in row:
            result[key] = dict(scoring.dimensions(row), source="recorded")
        elif data and key in data["attempts"]:
            record = data["attempts"][key]
            source = "audit" if record["evidence"] == "retained" else "legacy"
            result[key] = dict({k: v for k, v in record.items() if k not in ("evidence", "record_sha256")}, source=source)
        else:
            result[key] = dict(scoring.legacy(row), source="legacy")
    return result


def _fraction(t):
    decided = t["pass"] + t["fail"]
    text = f"{t['pass']}/{decided}"
    if t["unknown"]:
        text += f" (+{t['unknown']} s/d)"
    return text


def report(paths):
    lines = ["# Auditoría multidimensional · versión derivada", ""]
    lines.append(
        "Informe derivado de las exportaciones publicadas y de `scoring.json`. Los aciertos estrictos y "
        "[final.md](final.md) no cambian. «s/d» indica intentos sin evidencia suficiente: nunca cuentan como "
        "acierto ni como fallo. El techo hipotético no es una puntuación observada."
    )
    lines.append("")
    configs = []
    for path in paths:
        protocol = json.loads((path / "protocol.json").read_text())
        dims = dims_for(path)
        rows = read_rows(path)
        sidecar = overlay(path)
        for effort in EFFORTS:
            keys = sorted(k for k in dims if k.startswith(effort + "/"))
            configs.append((protocol, effort, {k: dims[k] for k in keys}, {k: rows[k.split("/")[1], effort] for k in keys}, sidecar))
    lines.append("## Procedencia\n")
    lines.append("| Configuración | Escalas | scores.jsonl (sha256) | Evidencia privada |")
    lines.append("|---|---|---|---:|")
    for protocol, effort, dims, _, sidecar in configs:
        evidence = Counter(r["evidence"] for k, r in (sidecar or {"attempts": {}})["attempts"].items() if k.startswith(effort + "/"))
        versions = f"scoring v{scoring.SCORING_VERSION} · normalización v{normalize.NORMALIZATION_VERSION}"
        digest = sidecar["scores_sha256"][:16] if sidecar else "—"
        lines.append(f"| {protocol['model']} {effort} | {versions} | `{digest}` | {evidence.get('retained', 0)}/{len(dims)} |")
    lines.append("\n## Dimensiones\n")
    lines.append("Cada celda es aciertos sobre intentos decididos. La cobertura semántica incluye los s/d en el denominador aplicable.\n")
    lines.append("| Configuración | Estricto | Semántica | Cobertura semántica | Formato | Flujo y evidencia | Herramientas "
                 "| Parche válido | Entrega en plazo |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for protocol, effort, dims, _, _ in configs:
        values = list(dims.values())
        t = {k: scoring.tally(values, k) for k in ("strict", "semantic", "format", "workflow", "tools", "patch", "budget")}
        coverage = f"{t['semantic']['pass'] + t['semantic']['fail']}/{t['semantic']['applicable']}"
        lines.append(
            f"| {protocol['model']} {effort} | {t['strict']['pass']}/{t['strict']['n']} | {_fraction(t['semantic'])} | "
            f"{coverage} | {_fraction(t['format'])} | {_fraction(t['workflow'])} | {_fraction(t['tools'])} | {_fraction(t['patch'])} | {_fraction(t['budget'])} |"
        )
    lines.append("\n## Semántica por familia\n")
    lines.append("| Familia | " + " | ".join(f"{p['model']} {e}" for p, e, *_ in configs) + " |")
    lines.append("|---|" + "---:|" * len(configs))
    for family, title in CATEGORIES.items():
        cells = []
        for _, _, dims, rows, _ in configs:
            values = [d for k, d in dims.items() if rows[k]["category"] == family]
            cells.append(_fraction(scoring.tally(values, "semantic")))
        lines.append(f"| {title} | " + " | ".join(cells) + " |")
    lines.append("\n## Motivos de fallo\n")
    lines.append("Un intento puede tener varios motivos.\n")
    reasons = sorted({r for config in configs for d in config[2].values() for r in d["reasons"]})
    lines.append("| Motivo | " + " | ".join(f"{p['model']} {e}" for p, e, *_ in configs) + " |")
    lines.append("|---|" + "---:|" * len(configs))
    for reason in reasons:
        counts = [sum(reason in d["reasons"] for d in dims.values()) for _, _, dims, _, _ in configs]
        lines.append(f"| {scoring.REASONS[reason]} (`{reason}`) | " + " | ".join(map(str, counts)) + " |")
    lines.append("\n## Casos auditados\n")
    lines.append("Fallos estrictos de formato, herramientas, respuesta o plazo. La evidencia «retenida» procede de la reproducción de la traza privada original.\n")
    lines.append("| Caso | Configuración | Veredicto estricto | Semántica | Formato | Herramientas | Parche | Presupuesto | Motivos | Evidencia |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    focus = {"invalid_json", "invalid_tool", "timeout", "request_budget", "no_final", "wrong_answer", "length"}
    for protocol, effort, dims, rows, sidecar in configs:
        for key, d in dims.items():
            row = rows[key]
            if row["status"] not in focus:
                continue
            evidence = sidecar["attempts"][key]["evidence"] if sidecar else "public_only"
            lines.append(
                f"| {key.split('/')[1]} | {protocol['model']} {effort} | {row['status']} | {d['semantic']} | {d['format']} | "
                f"{d['tools']} | {d['patch']} | {d['budget']} | {', '.join(d['reasons'])} | {evidence} |"
            )
    lines.append("\n## Observado frente a techo hipotético\n")
    lines.append(
        "El techo suma a los aciertos estrictos los intentos con semántica o parche correctos que fallaron solo "
        "por formato o por plazo. Sirve para dimensionar el efecto de la entrega, no como puntuación.\n"
    )
    lines.append("| Configuración | Estricto observado | Solo formato | Solo entrega | Techo hipotético |")
    lines.append("|---|---:|---:|---:|---:|")
    for protocol, effort, dims, rows, _ in configs:
        strict = sum(d["strict"] == "pass" for d in dims.values())
        form = sum(d["strict"] == "fail" and d["semantic"] == "pass" and d["format"] == "fail"
                   and d["budget"] == "within" and d["workflow"] != "fail" for d in dims.values())
        late = sum(d["strict"] == "fail" and d["semantic"] == "pass" and d["budget"] == "exceeded" for d in dims.values())
        lines.append(f"| {protocol['model']} {effort} | {strict}/{len(dims)} | {form} | {late} | {strict + form + late}/{len(dims)} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("classify", help="Write scoring.json next to a public export")
    cmd.add_argument("public", type=Path)
    cmd.add_argument("--private", type=Path, help="Original matrix directory with retained traces")
    cmd = sub.add_parser("report", help="Print the derived report")
    cmd.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args()
    if args.command == "classify":
        data = classify(args.public, args.private)
        (args.public / SIDECAR).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(args.public / SIDECAR, Counter(r["evidence"] for r in data["attempts"].values()))
    else:
        print(report(args.paths), end="")


if __name__ == "__main__":
    main()
