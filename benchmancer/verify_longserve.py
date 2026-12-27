"""Compare a recorded run with independently supplied LongServe inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from .longcases import BENCHMANCER, VERSION, Case, Corpus, canonical, scenario, sha
from .longreport import summarize
from .longserve import read_plan


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_cases(path, source):
    """Rebuild the oracle and source order without a tokenizer or a server."""
    with path.open(encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            case = Case(**{key: row[key] for key in Case.__annotations__})
            _, records, _, _, answer = scenario(case, source.facts)
            evidence = [(a["target"], a["ref"]) for a in row["evidence"]]
            if answer != row["expected"] or evidence != [(pct, ref) for pct, ref, _ in records]:
                raise ValueError("mismatched answer key or evidence")
            offset = row.get("alignment_offset", 0)
            entries = row["sources"]
            order = source.order(case.split, case.salt)
            if (type(offset) is not int or not 0 <= offset < 8 or not entries
                    or [loc for loc, _ in entries] != order[offset:offset+len(entries)]
                    or any(type(n) is not int or n <= 0 for _, n in entries)):
                raise ValueError("mismatched source order")
            if any(not re.fullmatch("[0-9a-f]{64}", row[k]) for k in ("messages_sha256", "tokens_sha256")):
                raise ValueError("invalid render digest")


def verify(directory, corpus, plan, model, profile, effort="none"):
    """Read closed files only. A complete record can include failed attempts."""
    directory = Path(directory).resolve()
    source = Corpus(corpus)
    expected = {
        "version": VERSION,
        "benchmancer_base": BENCHMANCER,
        "corpus_sha256": source.digest,
        "inventory": source.inventory,
        "plan": [vars(wave) for wave in read_plan(plan)],
        "profile": profile,
        "request": dict(model=model, temperature=0, reasoning_effort=effort, loop_guard=False),
        "modules": {p.name: digest(p) for p in Path(__file__).parent.glob("long*.py")},
    }
    raw = (directory / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict):
        raise ValueError("invalid run manifest")
    for name, value in expected.items():
        if canonical(manifest.get(name)) != canonical(value):
            raise ValueError(f"mismatched {name}")
    if manifest.get("run_id") != directory.name:
        raise ValueError("mismatched run ID")
    health = manifest.get("health")
    if not isinstance(health, dict) or health.get("model") != model:
        raise ValueError("mismatched health model")
    if health.get("ready") is not True:
        raise ValueError("server was not ready")
    names = ["manifest.json", "cases.jsonl", "groups.jsonl", "requests.jsonl", "events.jsonl"]
    sensors = ["resource-samples.jsonl", "activity.jsonl"]
    if manifest["sensors"] is not None:
        if not isinstance(manifest["sensors"], dict) or not manifest["sensors"]:
            raise ValueError("invalid sensor inventory")
        names.extend(sensors)
    elif any((directory / name).exists() for name in sensors):
        raise ValueError("unexpected sensor files")
    files = {name: digest(directory / name) for name in names}
    _check_cases(directory / "cases.jsonl", source)
    summary = summarize(directory)
    if summary["missing_groups"]:
        raise ValueError("incomplete collection: use the ordinary report to inspect missing groups")
    if files["manifest.json"] != sha(raw) or any(digest(directory / k) != v for k, v in files.items()):
        raise ValueError("collection changed during verification")
    groups = summary["groups"]
    return dict(schema=1, recorded_sha256=sha(canonical(files)), files=files,
                report_sha256=sha(canonical(summary)), plan_sha256=summary["plan_sha256"],
                verifier_sha256=digest(Path(__file__)), corpus_sha256=source.digest,
                group_status_counts=dict(Counter(g["status"] for g in groups)),
                valid_groups=sum(g["valid"] for g in groups),
                planned_requests=sum(w["sessions"] for w in expected["plan"]),
                submitted=sum(g["attempted"] for g in groups),
                individual_passed=sum(g["individual_passed"] for g in groups),
                passed=sum(g["passed"] for g in groups),
                status_counts=summary["status_counts"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--corpus", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", default="none", choices=("none", "low"))
    args = parser.parse_args(argv)
    try:
        receipt = verify(**vars(args))
    except (OSError, KeyError, TypeError, ValueError, UnicodeError) as error:
        parser.error(str(error))
    print(canonical(receipt))


if __name__ == "__main__":
    main()
