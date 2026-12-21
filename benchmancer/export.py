"""Export a completed matrix without agent messages, patches or tool arguments."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from . import scoring
from .cases import canonical
from .matrix import EFFORTS, PROJECTS, settings
from .matrix_report import load_runs


def score(row):
    fields = (
        "case", "seed", "repo", "base", "fix", "category", "settings", "model",
        "label", "fixture_sha256", "passed", "status", "seconds", "calls",
        "patch_status", "final", "exhausted", "exit",
    )
    result = {key: row[key] for key in fields if key in row}
    result["versions"] = {key: row["versions"][key] for key in ("image", "opencode")}
    result["violation"] = bool(row.get("violation"))
    if "scoring" in row:
        result["scoring"] = scoring.public(row["scoring"])
    for phase in ("public", "hidden"):
        if row.get(phase):
            result[phase] = {k: v for k, v in row[phase].items() if type(v) is int}
    result["trace"] = []
    for turn in row["trace"]:
        usage = turn.get("usage") or {}
        result["trace"].append({
            "finish": turn.get("finish"),
            "usage": {k: usage[k] for k in ("prompt_tokens", "completion_tokens") if type(usage.get(k)) is int},
        })
    return result


def export(source, destination):
    runs = load_runs([source])
    protocol = json.loads((source / "protocol.json").read_text())
    cases = {name: asdict(project) for name, project in PROJECTS.items()}
    if canonical(protocol["cases"]) != canonical(cases) or protocol["settings"] != list(map(settings, EFFORTS)):
        raise ValueError("different case definitions or generation settings")
    public = {key: protocol[key] for key in ("version", "model", "label", "timeout", "max_requests", "settings", "cases")}
    scores = []
    for rows in runs.values():
        for name in PROJECTS:
            if rows.get(name, {}).get("passed") is None:
                raise ValueError(f"{name}: export requires a complete matrix")
            scores.append(score(rows[name]))
    public["versions"] = scores[0]["versions"]
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "protocol.json").write_text(json.dumps(public, ensure_ascii=False, indent=2) + "\n")
    (destination / "scores.jsonl").write_text("".join(canonical(row) + "\n" for row in scores))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    export(args.source, args.destination)


if __name__ == "__main__":
    main()
