"""Paired report across models and reasoning levels, restricted to common scored cases."""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median

from .matrix import EFFORTS, PROJECTS, read_rows

CATEGORIES = {
    "simple": "Bugs sencillos",
    "multifile": "Bugs en varios módulos",
    "feature": "Funcionalidad",
    "refactor": "Refactorización y eficiencia",
    "planning": "Planificación",
    "delegation": "Delegación",
    "assistance": "Asistencia",
}


def load_runs(paths):
    protocol = None
    runs = {}
    fixtures = {}
    for path in paths:
        current = json.loads((path / "protocol.json").read_text())
        model, label = current.pop("model"), current.pop("label")
        if protocol is not None and protocol != current:
            raise ValueError(f"{path}: different protocols")
        protocol = current
        rows = read_rows(path)
        for effort in EFFORTS:
            key = (model, label, effort)
            if key in runs:
                raise ValueError(f"{path}: duplicate configuration")
            runs[key] = {}
            for (name, level), row in rows.items():
                if level != effort:
                    continue
                if row["model"] != model or row["label"] != label or row["versions"] != current["versions"]:
                    raise ValueError(f"{path}: unexpected model or environment")
                if row["passed"] is not None:
                    digest = row["fixture_sha256"]
                    if fixtures.setdefault((name, effort), digest) != digest:
                        raise ValueError(f"{name}: mismatched fixture")
                runs[key][name] = row
    return runs


def paired(left, right, names):
    wins = sum(right[n]["passed"] and not left[n]["passed"] for n in names)
    losses = sum(left[n]["passed"] and not right[n]["passed"] for n in names)
    return wins, len(names) - wins - losses, losses


def tokens(rows):
    counts = [(turn.get("usage") or {}).get("completion_tokens") for row in rows for turn in row["trace"]]
    known = [count for count in counts if count is not None]
    if not known:
        return "s/d"
    return ("≥" if len(known) < len(counts) else "") + str(sum(known))


def verdict(row):
    suffix = " (parche válido)" if not row["passed"] and row.get("patch_status") == "pass" else ""
    return row["status"] + suffix


def report(runs, partial=False):
    shared = {n for n in PROJECTS if all(r.get(n, {}).get("passed") is not None for r in runs.values())}
    if not partial and len(shared) != len(PROJECTS):
        raise ValueError(f"only {len(shared)} complete cases, use --partial to inspect progress")
    print("# Evaluación de proyectos" + (" · provisional" if partial else ""))
    print(f"\n{len(shared)} de {len(PROJECTS)} problemas con veredicto en todas las configuraciones.\n")
    labels = []
    for i, ((model, label, effort), rows) in enumerate(runs.items()):
        labels.append(f"{model} {effort} ({i + 1})")
        errors = sum(r["passed"] is None for r in rows.values())
        print(f"- {labels[-1]} · {label} · {len(rows)} registros, {errors} errores de infraestructura")
    if not shared:
        return
    print("\nSolo se comparan los mismos problemas. Cada columna muestra aciertos.\n")
    print("| Familia | Casos | " + " | ".join(labels) + " |")
    print("|---|---:|" + "---:|" * len(labels))
    for k, title in list(CATEGORIES.items()) + [(None, "Total")]:
        names = [n for n in shared if not k or PROJECTS[n].category == k]
        scores = [sum(rows[n]["passed"] for n in names) for rows in runs.values()]
        print(f"| {title} | {len(names)} | " + " | ".join(map(str, scores)) + " |")
    print("\n| Cambio | Mejoran | Empatan | Empeoran |\n|---|---:|---:|---:|")
    for i, (a, left) in enumerate(runs.items()):
        for j, (b, right) in enumerate(runs.items()):
            if i < j and (a[:2] == b[:2] or a[2] == b[2]):
                w, t, l = paired(left, right, shared)
                print(f"| {labels[i]} → {labels[j]} | {w} | {t} | {l} |")
    print("\n| Configuración | Mediana s | Total s | Tokens de salida | Límites de salida | Acciones prohibidas |")
    print("|---|---:|---:|---:|---:|---:|")
    for label, rows in zip(labels, runs.values()):
        data = [rows[n] for n in shared]
        times = [r["seconds"] for r in data]
        total = tokens(data)
        lengths = sum(t.get("finish") == "length" for r in data for t in r["trace"])
        violations = sum(bool(r.get("violation")) for r in data)
        print(f"| {label} | {median(times):.1f} | {sum(times):.1f} | {total} | {lengths} | {violations} |")
    print(
        "\n≥ indica un mínimo por falta de datos de consumo en alguna llamada. Un parche válido sin entrega completa no suma un acierto.\n"
    )
    for label, rows in zip(labels, runs.values()):
        counts = Counter(verdict(rows[n]) for n in shared)
        print(f"- {label} · " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print("\n| Caso | " + " | ".join(labels) + " |")
    print("|---|" + "---|" * len(labels))
    for n in PROJECTS:
        if n in shared:
            print(
                f"| [{n}](https://github.com/{PROJECTS[n].repo}/commit/{PROJECTS[n].fix}) | "
                + " | ".join(verdict(rows[n]) for rows in runs.values())
                + " |"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    report(load_runs(args.paths), args.partial)


if __name__ == "__main__":
    main()
