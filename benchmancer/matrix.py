"""Resumable low/high evaluation of pinned upstream projects, one model per directory."""

import argparse
import fcntl
import json
import os
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import opencode, scoring
from .cases import canonical
from .repairs import CASES, WORKFLOWS

PROJECTS = CASES | WORKFLOWS
EFFORTS = ("low", "high")


def settings(effort):
    return {"temperature": 0, "max_tokens": 8192, "reasoning_effort": effort}


def schedule(names, efforts):
    for i, name in enumerate(names):
        for effort in efforts[::-1] if i % 2 else efforts:
            yield name, effort


def atomic(path, content):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        out.write(content)
    Path(out.name).replace(path)


def read_rows(directory):
    rows = {}

    def add(name, effort, row, path):
        if (
            name not in PROJECTS
            or effort not in EFFORTS
            or (name, effort) in rows
            or row["case"].split("/")[-1] != name
            or row["fix"] != PROJECTS[name].fix
            or row["settings"] != settings(effort)
            or row["category"] != PROJECTS[name].category
        ):
            raise ValueError(f"inconsistent or duplicate result in {path}")
        rows[name, effort] = row

    public = directory / "scores.jsonl"
    if public.exists():
        for line in public.read_text().splitlines():
            row = json.loads(line)
            add(row["case"].split("/")[-1], row["settings"]["reasoning_effort"], row, public)
    else:
        for effort in EFFORTS:
            for path in sorted((directory / effort).glob("*/result.json")):
                add(path.parent.name, effort, json.loads(path.read_text()), path)
    return rows


def save(directory, rows, row):
    key = name, effort = row["case"].split("/")[-1], row["settings"]["reasoning_effort"]
    dest = directory / effort / name
    dest.mkdir(parents=True, exist_ok=True)
    atomic(dest / "result.json", canonical(row) + "\n")
    rows[key] = row
    atomic(
        dest.parent / "results.jsonl",
        "".join(canonical(r) + "\n" for (_, e), r in rows.items() if e == effort),
    )


def run(args):
    if (args.out / "scores.jsonl").exists():
        raise ValueError("published scores are read-only, use a fresh directory")
    versions = opencode.environment(args.image)
    protocol = canonical(
        {
            "version": 1,
            "model": args.model,
            "label": args.label,
            "versions": versions,
            "settings": list(map(settings, EFFORTS)),
            "timeout": args.timeout,
            "max_requests": args.max_requests,
            "cases": {n: asdict(c) for n, c in PROJECTS.items()},
        }
    )
    manifest = args.out / "protocol.json"
    if manifest.exists() and manifest.read_text() != protocol:
        raise ValueError("model, environment or protocol changed, use a fresh directory")
    atomic(manifest, protocol)
    rows = read_rows(args.out)
    errors = 0
    for name, effort in schedule(args.only, args.efforts):
        previous = rows.get((name, effort))
        if previous and previous["status"] != "infrastructure":
            continue
        if args.limit == 0:
            break
        dest = args.out / effort / name
        dest.mkdir(parents=True, exist_ok=True)
        attempt = Path(tempfile.mkdtemp(dir=dest, prefix="attempt-"))
        project = PROJECTS[name]
        if name in CASES:
            evaluate = opencode.evaluate
        else:
            from .workflows import evaluate
        print("start", name, effort, flush=True)
        try:
            row = evaluate(args, name, project, attempt, settings(effort), versions)
        except (
            OSError,
            RuntimeError,
            subprocess.SubprocessError,
            json.JSONDecodeError,
        ) as exc:
            row = {
                "model": args.model,
                "label": args.label,
                "case": ("opencode/" if name in CASES else "workflow/") + name,
                "seed": 0,
                "fix": project.fix,
                "category": project.category,
                "settings": settings(effort),
                "versions": versions,
                "status": "infrastructure",
                "error": str(exc),
                "passed": None,
            }
            row["scoring"] = scoring.legacy(row)
        row["artifacts"] = str(Path(effort) / name / attempt.name)
        atomic(attempt / "record.json", canonical(row))
        save(args.out, rows, row)
        print(
            name,
            effort,
            row["status"],
            row.get("seconds"),
            row.get("error", "")[:120],
            flush=True,
        )
        errors += row["status"] == "infrastructure"
        if errors >= 2:
            break
        if args.limit is not None:
            args.limit -= 1
    return 2 if errors else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("build-quality/oc"))
    parser.add_argument("--image", default="quality-opencode:local")
    parser.add_argument("--only", nargs="+", choices=PROJECTS, default=list(PROJECTS))
    parser.add_argument("--efforts", nargs="+", choices=EFFORTS, default=EFFORTS)
    parser.add_argument("--limit", type=int, help="Maximum number of new attempts in this invocation")
    parser.set_defaults(timeout=360, max_tokens=8192, max_requests=40)
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error("run the benchmark as a non-root user")
    if len(set(args.only)) != len(args.only) or len(set(args.efforts)) != len(args.efforts):
        parser.error("duplicate selection")
    if args.limit is not None and args.limit < 0:
        parser.error("negative limit")
    args.out.mkdir(exist_ok=True, parents=True)
    with (args.out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        raise SystemExit(run(args))


if __name__ == "__main__":
    main()
