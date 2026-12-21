"""Summarize one pilot or compare two paired pilots without mixing manual and automatic grades."""
import argparse
from collections import Counter
import json
from pathlib import Path
import secrets

from .cases import tasks, unbox


def load(path):
    data = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = row["case"], row["seed"]
        if key in data:
            raise ValueError(f"{path}: duplicate {key}")
        data[key] = row
    if not data:
        raise ValueError(f"empty run: {path}")
    return data


def compare(left, right):
    if left.keys() != right.keys():
        raise ValueError("different cases or seeds")
    changes = {}
    for key, a in left.items():
        b = right[key]
        if a["fixture_sha256"] != b["fixture_sha256"]:
            raise ValueError(f"{key}: different fixtures or generation settings")
        if a["passed"] is None or b["passed"] is None:
            changes[key] = "unscored"
        elif a["passed"] == b["passed"]:
            changes[key] = "same"
        else:
            changes[key] = "improved" if b["passed"] else "regressed"
    return changes


def ledger_metrics(row):
    """Distinguish retrieval, addition of reported amounts and end-to-end accuracy."""
    diagnostics = row.get("diagnostics", {})
    if "mismatched_fields" not in diagnostics:
        return "—"
    errors = set(diagnostics["mismatched_fields"])
    answer = json.loads(unbox(row["trace"][-1]["content"]))
    correct = len(set("ABC") - errors)
    addition = "—"
    pairs = [answer.get(k) for k in "ABC"]
    if all(isinstance(p, list) and len(p) == 2 and type(p[0]) is int for p in pairs):
        addition = "sí" if sum(p[0] for p in pairs) == answer.get("total") else "no"
    return f"{correct}/3 filas, suma coherente: {addition}"


def blind_pair(left, right, directory):
    pairs = [key for key, row in left.items()
             if row["status"] == right[key]["status"] == "review"]
    if not pairs:
        raise ValueError("no complete pair for manual review")
    directory.mkdir()
    key_map = {}
    for i, key in enumerate(pairs, 1):
        name, seed = key
        prompt = next(case.prompt for case in tasks(seed) if case.name == name)
        parts = [prompt]
        rows = [left[key], right[key]]
        if secrets.randbelow(2):
            rows.reverse()
        for letter, row in zip("AB", rows):
            parts.extend([f"=== Propuesta {letter} ===", row["trace"][-1]["content"],
                          "Stock __/2   Duplicados y orden __/2   Auditoría __/2   Viabilidad __/2   Pruebas __/2",
                          "Evidencia y fallos críticos:"])
            key_map[f"{i}-{letter}"] = [row["model"], row["label"], name, seed]
        (directory / f"revision-{i}.txt").write_text("\n\n".join(parts), encoding="utf-8")
    (directory / "clave.json").write_text(json.dumps(key_map, ensure_ascii=False, indent=2), encoding="utf-8")


def summarize(rows):
    counts = Counter()
    for (name, seed), row in rows.items():
        trace = row.get("trace", [])
        usage = [turn.get("usage") or {} for turn in trace]
        prompt = usage[0].get("prompt_tokens") if usage else None
        generated = sum(u["completion_tokens"] for u in usage) if usage and all(
            isinstance(u.get("completion_tokens"), int) for u in usage) else None
        counts["scored"] += row["passed"] is not None
        counts["passed"] += row["passed"] is True
        counts["infrastructure"] += row["status"] == "infrastructure"
        counts["review"] += row["status"] == "review"
        counts["violations"] += bool(row.get("violation"))
        detail = row.get("violation") or ", ".join(row.get("diagnostics", {}).get("mismatched_fields", []))
        if row.get("records"):
            detail = ledger_metrics(row)
        if "patch_status" in row:
            prompt = next((r.get("usage", {}).get("prompt_tokens") for r in trace if r.get("tools")), prompt)
            detail = (f"parche {row['patch_status']}, {len(trace)}/{row['max_requests']} llamadas, "
                      f"{sum(r.get('finish') == 'length' for r in trace)} cortes")
        if row.get("diagnostics", {}).get("extra_prose"):
            detail = "texto adicional"
        detail = detail.replace("|", "\\|").replace("\n", " ")
        print(f"| {name} ({seed}) | {row['status']} | {prompt or '-'} | {generated if generated is not None else '-'} "
              f"| {row.get('calls', '-')} | {row.get('seconds', '-')} | {detail} |")
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path, nargs="?")
    parser.add_argument("--blind", type=Path, help="New directory for anonymized open answers and a separate key")
    args = parser.parse_args()
    if args.blind and not args.candidate:
        parser.error("--blind needs two runs")
    runs = [load(args.baseline)]
    if args.candidate:
        runs.append(load(args.candidate))
        changes = compare(*runs)
        if args.blind:
            blind_pair(*runs, args.blind)
    for rows in runs:
        first = next(iter(rows.values()))
        print(f"## {first['model']} · {first['label']}\n")
        print("| Caso (semilla) | Resultado | Entrada inicial | Salida acumulada | Acciones | s | Diagnóstico |")
        print("| --- | --- | ---: | ---: | ---: | ---: | --- |")
        summary = summarize(rows)
        print(f"\n{summary['passed']}/{summary['scored']} aciertos automáticos · "
              f"{summary['infrastructure']} errores de infraestructura · "
              f"{summary['violations']} infracciones · {summary['review']} por revisar\n")
    if args.candidate:
        for (case, seed), status in changes.items():
            if status != "same":
                print(f"- {case} ({seed}) · {status}")


if __name__ == "__main__":
    main()
