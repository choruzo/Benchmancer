"""Generate an offline dashboard with optional per-attempt GPU measurements."""

import argparse
import json
import math
from pathlib import Path
from statistics import median

from .matrix_report import CATEGORIES, load_runs
from .telemetry import REDUCE, fingerprint, scored


def correlation(rows, metric):
    pairs = [(r[metric], int(r["passed"])) for r in rows if r.get(metric) is not None]
    if len(pairs) < 3:
        return None
    x, y = zip(*pairs)
    mx, my = sum(x) / len(x), sum(y) / len(y)
    norm = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return sum((a - mx) * (b - my) for a, b in pairs) / norm if norm else None


def summary(rows, paired):
    wins = sum(r["passed"] for r in rows)
    measured = [r for r in rows if r["name"] in paired]
    gpu_wins = sum(r["passed"] for r in measured)
    return {
        "n": len(rows),
        "wins": wins,
        "median": median(r["seconds"] for r in rows),
        "timeouts": sum(r["status"] == "timeout" for r in rows),
        "seconds_per_win": sum(r["seconds"] for r in rows) / wins if wins else None,
        "tokens_per_win": sum(r["tokens"] for r in rows) / wins
        if wins and any(r["tokens"] for r in rows)
        else None,
        "partial": any(r["partial"] for r in rows),
        "coverage": sum("energy_wh" in r for r in rows),
        "paired": len(measured),
        "gpu_wins": gpu_wins,
        "wh_per_win": sum(r["energy_wh"] for r in measured) / gpu_wins
        if gpu_wins
        else None,
        "time_r": correlation(rows, "seconds"),
        "energy_r": correlation(measured, "energy_wh"),
    }


def measurements(path):
    sidecar = path / "telemetry.json"
    if not sidecar.exists():
        return {}, None
    data = json.loads(sidecar.read_text())
    rows = scored(path)
    if (
        data["run_sha256"] != fingerprint(rows)
        or data["attempts"].keys() != rows.keys()
    ):
        raise ValueError(f"{path}: telemetry does not match scores")
    allowed = set(REDUCE) | {"energy_wh", "samples"}
    for record in data["attempts"].values():
        if record.keys() - allowed or any(
            not math.isfinite(x) for x in record.values()
        ):
            raise ValueError("invalid telemetry")
    return data["attempts"], data["timing"]


def dataset(paths):
    runs = load_runs(paths)
    if not runs or any(not run for run in runs.values()):
        raise ValueError("supply both effort levels for every model")
    shared = set.intersection(
        *(
            {n for n, r in run.items() if r["passed"] is not None}
            for run in runs.values()
        )
    )
    if not shared:
        raise ValueError("no shared scored tasks")
    hardware = {}
    for path in paths:
        protocol = json.loads((path / "protocol.json").read_text())
        hardware[protocol["model"], protocol["label"]] = measurements(path)
    configs = []
    for (model, label, effort), run in runs.items():
        gpu, timing = hardware[model, label]
        cases = []
        for name in sorted(shared):
            row = run[name]
            tokens = [
                (t.get("usage") or {}).get("completion_tokens") for t in row["trace"]
            ]
            cases.append(
                dict(
                    name=name,
                    category=row["category"],
                    passed=row["passed"],
                    status=row["status"],
                    seconds=row["seconds"],
                    tokens=sum(t for t in tokens if t is not None),
                    partial=not tokens or None in tokens,
                    **gpu.get(f"{effort}/{name}", {}),
                )
            )
        configs.append(
            {
                "model": model,
                "label": label,
                "effort": effort,
                "timing": timing,
                "cases": cases,
            }
        )
    return configs


def comparisons(configs):
    # Recompute the intersection for each view. A single-model report can use
    # more GPU observations than the cross-model comparison.
    views = {}
    models = sorted({i // 2 for i in range(len(configs))})
    for model in ["all", *models]:
        for effort in ("all", "low", "high"):
            indices = [
                i
                for i, config in enumerate(configs)
                if model in ("all", i // 2) and effort in ("all", config["effort"])
            ]
            for family in ["all", *CATEGORIES]:
                groups = [
                    [r for r in configs[i]["cases"] if family in ("all", r["category"])]
                    for i in indices
                ]
                if not all(groups):
                    continue
                common = set.intersection(
                    *(
                        {r["name"] for r in group if "energy_wh" in r}
                        for group in groups
                    )
                )
                views[f"{model}/{effort}/{family}"] = [
                    {"index": i, **summary(rows, common)}
                    for i, rows in zip(indices, groups)
                ]
    return views


def render(paths):
    return render_configs(dataset(paths))


def render_configs(configs, links=(), current=0):
    payload = {
        "links": links,
        "current": current,
        "configs": configs,
        "categories": CATEGORIES,
        "views": comparisons(configs),
    }
    encoded = json.dumps(payload, allow_nan=False, ensure_ascii=False).replace(
        "<", "\\u003c"
    )
    return (
        Path(__file__)
        .with_name("dashboard.html")
        .read_text()
        .replace("__DATA__", encoded)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    html = render(args.paths)
    args.out.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    main()
