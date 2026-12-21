"""Join raw Prometheus gauge samples to timed matrix attempts without modifying scores."""

import argparse
import hashlib
import itertools
import json
import math
import os
import statistics
import urllib.parse
import urllib.request
from bisect import bisect_left
from pathlib import Path

from .cases import canonical
from .matrix import read_rows

REDUCE = {
    "power_w": statistics.mean,
    "hotspot_c": max,
    "vram_mib": max,
    "busy_pct": statistics.mean,
}


def query(url, selector, start, end):
    params = urllib.parse.urlencode(
        {"query": f"{selector}[{math.ceil(end - start) + 1}s]", "time": end}
    )
    headers = {}
    if os.getenv("BENCHMANCER_PROM_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["BENCHMANCER_PROM_TOKEN"]
    request = urllib.request.Request(
        url.rstrip("/") + "/api/v1/query?" + params, headers=headers
    )
    with urllib.request.urlopen(request, timeout=30) as reply:
        body = json.load(reply)
    if body.get("status") != "success" or body.get("warnings"):
        raise ValueError("Prometheus returned an error or partial data")
    series = body["data"]["result"]
    if len(series) != 1:
        raise ValueError(f"{selector}: expected exactly one series, got {len(series)}")
    return sorted(
        (float(t), float(v)) for t, v in series[0]["values"] if math.isfinite(float(v))
    )


def summarize(series, start, seconds, interval):
    end = start + seconds
    result = {}
    for key, samples in series.items():
        window = samples[bisect_left(samples, (start,)) : bisect_left(samples, (end,))]
        if (
            len(window) < 2
            or window[0][0] - start > interval
            or end - window[-1][0] > interval
            or any(b[0] - a[0] > 1.5 * interval for a, b in itertools.pairwise(window))
        ):
            continue
        value = REDUCE[key](v for _, v in window)
        result[key] = round(value, 3)
        if key == "power_w":
            result["samples"] = len(window)
            result["energy_wh"] = round(value * seconds / 3600, 5)
    return result


def fingerprint(rows):
    fields = ("model", "label", "fixture_sha256", "status", "passed", "seconds")
    identity = {key: [row[k] for k in fields] for key, row in rows.items()}
    return hashlib.sha256(canonical(identity).encode()).hexdigest()


def scored(directory):
    return {
        f"{effort}/{name}": r
        for (name, effort), r in read_rows(directory).items()
        if r["passed"] is not None
    }


def collect(rows, config, url, starts=None):
    interval, metrics = config["interval_s"], config["metrics"]
    if (
        not math.isfinite(interval)
        or interval <= 0
        or "power_w" not in metrics
        or metrics.keys() - REDUCE.keys()
    ):
        raise ValueError("invalid interval or metric configuration")
    if starts is None:
        starts = {key: r.get("started_at") for key, r in rows.items()}
        timing = "recorded"
    else:
        timing = "reconstructed"
    if (
        not rows
        or rows.keys() != starts.keys()
        or not all(t and math.isfinite(t) for t in starts.values())
    ):
        raise ValueError("need a start timestamp for each scored attempt")
    first = min(starts.values())
    last = max(starts[key] + row["seconds"] for key, row in rows.items())
    series = {
        key: query(url, selector, first, last) for key, selector in metrics.items()
    }
    values = {
        key: summarize(series, starts[key], row["seconds"], interval)
        for key, row in rows.items()
    }
    return {
        "run_sha256": fingerprint(rows),
        "timing": timing,
        "interval_s": interval,
        "attempts": values,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:9090")
    parser.add_argument(
        "--starts",
        type=Path,
        help="Local JSON map of effort/case to reconstructed Unix start time",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    starts = json.loads(args.starts.read_text()) if args.starts else None
    data = collect(
        scored(args.run), json.loads(args.config.read_text()), args.url, starts
    )
    with args.out.open("x") as out:
        json.dump(data, out, indent=2, sort_keys=True)
        out.write("\n")


if __name__ == "__main__":
    main()
