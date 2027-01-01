"""Audit a closed LongServe collection offline and publish aggregate results.

The module is deliberately not named ``long*.py``: the LongServe verifier pins
the digests of those modules, and an audit tool must not change what a recorded
run is checked against.

``audit`` reads a private run directory and writes sanitized per-wave rows plus
an audit record. ``analyze`` rebuilds the public tables from those two files
alone. Energy is recomputed here without calling ``longprobe.resources``.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from .configs import wilson
from .longcases import Case, Corpus, scenario
from .longreport import summarize

SCHEMA = "longserve-sweep-audit-1"
WH = 3600.0
REGISTRY = re.compile(r"registry / (\S+) / (\w+) / key=(V\d+)")
RELEASE = re.compile(r"/ release / (K\d+)=(V\d+)\n\S+ / debug / K\d+=(V\d+)")


def power_at(times, watts, t):
    """Linear interpolation between the two samples that bracket ``t``."""
    j = bisect_left(times, t)
    if j < len(times) and times[j] == t:
        return watts[j]
    if j == 0 or j == len(times):
        raise ValueError("time outside the sampled range")
    t0, t1 = times[j - 1], times[j]
    return watts[j - 1] + (watts[j] - watts[j - 1]) * (t - t0) / (t1 - t0)


def integrate(times, watts, start, end, period_ns):
    """Return (joules, coverage) for the closed interval [start, end].

    Breakpoints are the interval edges plus every sample strictly inside it.
    The power curve is the straight line between consecutive samples. Coverage
    fails when an edge is not bracketed, when no sample lies inside, when the
    nearest inside sample is more than one period from an edge, or when any
    bracketing step exceeds 1.5 periods.
    """
    if not start < end:
        return None, dict(status="empty_interval")
    lo, hi = bisect_right(times, start), bisect_left(times, end)
    inside = times[lo:hi]
    coverage = dict(inside=len(inside))
    if lo == 0 or hi == len(times) or len(inside) < 2:
        return None, dict(coverage, status="unbracketed")
    steps = [b - a for a, b in zip(times[lo - 1:hi], times[lo:hi + 1])]
    coverage.update(max_step_ms=max(steps) / 1e6,
                    edge_ms=max(inside[0] - start, end - inside[-1]) / 1e6)
    if inside[0] - start > period_ns or end - inside[-1] > period_ns:
        return None, dict(coverage, status="edge_gap")
    if max(steps) > 1.5 * period_ns:
        return None, dict(coverage, status="gap")
    points = [start, *inside, end]
    values = [power_at(times, watts, t) for t in points]
    joules = math.fsum((b - a) * (pa + pb) / 2 for a, b, pa, pb in zip(points, points[1:], values, values[1:])) / 1e9
    return joules, dict(coverage, status="ok")


def _runs(flags, times):
    """Longest run of consecutive flagged samples, as a sample count and a span in seconds."""
    best = (0, 0.0)
    count = first = 0
    for i, flag in enumerate(flags):
        if flag:
            first = i if count == 0 else first
            count += 1
            best = max(best, (count, (times[i] - times[first]) / 1e9))
        else:
            count = 0
    return best


def _json(text):
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def fenced(text):
    """True when the text is not JSON itself but one enclosing Markdown fence holds a JSON object."""
    fence = chr(96) * 3
    body = text.strip()
    if _json(text) is not None or not (body.startswith(fence) and body.endswith(fence) and len(body) > 6):
        return False
    return _json(body[3:-3].removeprefix("json").strip()) is not None


def unfence(text):
    return text.strip()[3:-3].removeprefix("json").strip() if fenced(text) else text


def classify(family, text, records, expected, asked, chosen=None):
    """Name the failure from recorded evidence. Never reads the grader's verdict.

    For single-key families, ``chosen[0]`` receives the target depth of the
    record whose value was returned, when the value occurs in the context.
    """
    chosen = chosen if chosen is not None else [None]
    answer = _json(text)
    if answer is None:
        return "unparseable"
    if set(answer) != set(expected):
        return "wrong_keys"
    if family in ("lookup", "absent"):
        value = answer["key"]
        if value == expected["key"]:
            return "abstained" if value == "UNKNOWN" else "correct"
        if value == "UNKNOWN":
            return "false_abstention"
        for position, _, block in records:
            ticket, env, key = REGISTRY.search(block).groups()
            if key == value:
                chosen[0] = position
                if ticket == asked and env == "production":
                    return "correct"  # unreachable for absent; kept for clarity
                if ticket == asked:
                    return "same_ticket_wrong_environment"
                if ticket == asked + "-archive":
                    return "near_match_suffix_archive"
                if ticket == asked + "-B":
                    return "near_match_suffix_B"
                return "other_record"
        return "value_not_in_context"
    if family.startswith("multi"):
        debug = {}
        for _, _, block in records:
            name, _, wrong = RELEASE.search(block).groups()
            debug[name] = wrong
        if answer == expected:
            return "correct"
        kinds = Counter("ok" if answer[k] == v else "debug_value" if answer[k] == debug[k]
                        else "value_not_in_context" for k, v in expected.items())
        if kinds["value_not_in_context"]:
            return "value_not_in_context"
        return "debug_value"
    raise ValueError(f"no taxonomy for {family}")


def _read(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def audit(run, corpus):
    """Return (waves, record) from a closed collection. Opens files read-only."""
    run = Path(run)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    summary = summarize(run)
    collector = {g["id"]: g for g in summary["groups"]}
    facts = Corpus(corpus).facts
    cases = {r["group"]: r for r in _read(run / "cases.jsonl")}
    requests = {r["group"]: r for r in _read(run / "requests.jsonl")}
    samples = _read(run / "resource-samples.jsonl")
    activity = _read(run / "activity.jsonl")
    period = manifest["sensors"]["interval_s"] * 1e9
    times = [s["ns"] for s in samples]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("non-monotonic samples")
    microwatts = [s["gpu_power_uw"] for s in samples]
    watts = [uw / 1e6 for uw in microwatts]
    cap = manifest["sensors"]["power_cap_uw"] / 1e6

    plan = manifest["plan"]
    spans = sorted((requests[w["id"]]["start_ns"], requests[w["id"]]["end_ns"]) for w in plan)
    # Idle reference: samples farther than one second from any wave.
    def busy(t):
        i = bisect_right(spans, (t, math.inf))
        near = spans[max(0, i - 1):i + 1]
        return any(a - 1e9 <= t <= b + 1e9 for a, b in near)
    idle = [w for t, w in zip(times, watts) if not busy(t)]
    idle_w = statistics.median(idle)

    act_times = [a["ns"] for a in activity]
    waves, diffs = [], []
    for spec in plan:
        wid = spec["id"]
        row, case, g = requests[wid], cases[wid], collector[wid]
        s = g["sessions"][0]
        start, end = row["start_ns"], row["end_ns"]
        joules, cover = integrate(times, watts, start, end, period)
        theirs = g["resources"]["energy_j"]
        if (joules is None) != (theirs is None):
            raise ValueError(f"coverage disagreement for {wid}")
        if joules is None:
            raise ValueError(f"energy unavailable for {wid}: {cover['status']}")
        diffs.append(abs(joules - theirs) / theirs)
        identity = Case(**{k: case[k] for k in Case.__annotations__})
        _, records, _, _, expected = scenario(identity, facts)
        if expected != case["expected"]:
            raise ValueError(f"oracle mismatch for {wid}")
        asked = "T-" + re.search(r"T-([0-9A-F]{8})", records[0][2]).group(1)
        wrapped = fenced(row["text"])
        chosen = [None]
        outcome = classify(spec["family"], unfence(row["text"]), records, expected, asked, chosen)
        if (outcome in ("correct", "abstained") and not wrapped) != row["score"]["strict"]:
            raise ValueError(f"taxonomy disagrees with the grade for {wid}")
        if (outcome in ("correct", "abstained")) != row["score"]["content"]:
            raise ValueError(f"taxonomy disagrees with the semantic grade for {wid}")
        lo, hi = bisect_left(times, start), bisect_right(times, end)
        a0, a1 = bisect_left(act_times, start), bisect_right(act_times, end)
        t = row["timings"]
        waves.append(dict(
            id=wid, family=spec["family"], window=spec["window"], depth=spec["depth"], seed=spec["seed"],
            lang=spec["lang"], reserve=spec["reserve"], prompt_tokens=case["prompt_n"],
            completion_tokens=row["usage"]["completion_tokens"], status=row["status"], submitted=s["submitted"],
            valid=g["valid"], passed=bool(g["passed"]), strict=row["score"]["strict"],
            semantic=row["score"]["content"], f1=round(row["score"]["f1"], 6), truncated=row["truncated"],
            outcome=outcome, fenced=wrapped, chosen_record_depth=chosen[0], instance=f"{spec['family']}-d{spec['depth']}-s{spec['seed']}", seconds=round(s["seconds"], 6), ttft_s=round(s["ttft_s"], 6),
            prefill_tps=round(s["prefill_tps"], 3), server_decode_tps=s["server_decode_tps"],
            cache_tokens=t.get("cache_n"), energy_j=theirs, energy_j_independent=joules,
            energy_status=g["resources"]["energy_status"], mean_w=joules / s["seconds"],
            incremental_j=joules - idle_w * s["seconds"], samples=cover["inside"],
            max_step_ms=round(cover["max_step_ms"], 3), samples_above_cap=sum(w > cap for w in watts[lo:hi]),
            peak_w=max(watts[lo:hi]), max_in_flight=max((activity[i]["in_flight"] for i in range(a0, a1)), default=None)))

    between = [activity[i]["in_flight"] for i, t in enumerate(act_times) if not busy(t)]
    above = [w > cap for w in watts]
    steps = [(b - a) / 1e6 for a, b in zip(times, times[1:])]
    record = dict(
        schema=SCHEMA, run_id=manifest["run_id"], protocol=manifest["version"], plan_sha256=summary["plan_sha256"],
        corpus_sha256=manifest["corpus_sha256"],
        sensor=dict(name=manifest["sensors"]["power"], device=manifest["sensors"]["device"],
                    power_cap_w=cap, interval_s=manifest["sensors"]["interval_s"], unit="microwatt",
                    samples=len(samples), all_whole_watts=all(uw % 1_000_000 == 0 for uw in microwatts),
                    step_ms=dict(median=statistics.median(steps), maximum=max(steps)),
                    span_s=(times[-1] - times[0]) / 1e9),
        integration=dict(waves=len(diffs), max_relative_difference=max(diffs),
                         method="trapezoid over the request interval, edges linearly interpolated"),
        idle=dict(samples=len(idle), median_w=idle_w, rule="samples more than 1 s from every request interval"),
        excursions=dict(samples_above_cap=sum(above), fraction_above_cap=sum(above) / len(above),
                        peak_w=max(watts), longest_run_above_cap=_runs(above, times),
                        longest_run_above_cap_plus_10w=_runs([w > cap + 10 for w in watts], times)),
        activity=dict(samples=len(activity), max_in_flight_in_waves=max(w["max_in_flight"] or 0 for w in waves),
                      max_in_flight_between_waves=max(between, default=None), between_samples=len(between)),
        host=dict(min_swap_free_bytes=min(s["SwapFree"] for s in samples),
                  max_swap_free_bytes=max(s["SwapFree"] for s in samples),
                  min_mem_available_bytes=min(s["MemAvailable"] for s in samples),
                  max_vram_used_bytes=max(s["mem_info_vram_used"] for s in samples),
                  vram_total_bytes=int(manifest["sensors"]["mem_info_vram_total"])),
        counts=dict(planned=len(plan), submitted=sum(w["submitted"] for w in waves),
                    valid=sum(w["valid"] for w in waves), passed=sum(w["passed"] for w in waves),
                    status=dict(summary["status_counts"])),
    )
    return waves, record


# ---------------------------------------------------------------- public report

def _pct(k, n):
    return f"{k}/{n}"


def _wh(j):
    return f"{j / WH:.3f}"


def _interval(k, n):
    lo, hi = wilson(k, n)
    return f"[{100 * lo:.0f} %, {100 * hi:.0f} %]"


def _median(xs):
    return statistics.median(xs)


def _k(n):
    return f"{n // 1024}K"


def analyze(directory):
    """Rebuild the published tables from waves.jsonl and audit.json only."""
    directory = Path(directory)
    waves = _read(directory / "waves.jsonl")
    record = json.loads((directory / "audit.json").read_text(encoding="utf-8"))
    if record["schema"] != SCHEMA or len(waves) != record["counts"]["planned"]:
        raise ValueError("unexpected audit record")
    windows = sorted({w["window"] for w in waves})
    families = sorted({w["family"] for w in waves}, key=["lookup", "absent", "multi4"].index)
    out = []
    p = out.append

    c = record["counts"]
    p("## Counts\n")
    p(f"Planned {c['planned']} · submitted {c['submitted']} · valid {c['valid']} · passed {c['passed']}\n")
    p("A wave's facts depend on family, depth and seed, not on the window. The same instance is")
    p("rendered at every window, so windows are repeated measurements of one instance, not new samples.\n")
    p("| Family | Distinct instances | Seeds | Valid | Exact | Semantic | Mean field F1 | Fenced JSON | Truncated |")
    p("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for f in families:
        rows = [w for w in waves if w["family"] == f]
        p(f"| `{f}` | {len({w['instance'] for w in rows})} | {len({w['seed'] for w in rows})} | "
          f"{sum(w['valid'] for w in rows)} | {_pct(sum(w['passed'] for w in rows), len(rows))} | "
          f"{_pct(sum(w['semantic'] for w in rows), len(rows))} | {statistics.fmean(w['f1'] for w in rows):.3f} | "
          f"{sum(w['fenced'] for w in rows)} | {sum(w['truncated'] for w in rows)} |")

    p("\n## Lookup by depth and window\n")
    p("Each cell holds three distinct seeds. Wilson 95 % intervals are for the row or column total.\n")
    p("| Depth | " + " | ".join(_k(x) for x in windows) + " | Total | Wilson 95 % |")
    p("|---|" + "---:|" * (len(windows) + 2))
    look = [w for w in waves if w["family"] == "lookup"]
    for d in sorted({w["depth"] for w in look}):
        cells = [[w for w in look if w["depth"] == d and w["window"] == x] for x in windows]
        k, n = sum(w["passed"] for w in look if w["depth"] == d), sum(w["depth"] == d for w in look)
        p(f"| {d} % | " + " | ".join(_pct(sum(w["passed"] for w in cell), len(cell)) for cell in cells)
          + f" | {_pct(k, n)} | {_interval(k, n)} |")
    totals = [(sum(w["passed"] for w in look if w["window"] == x), sum(w["window"] == x for w in look)) for x in windows]
    p("| Total | " + " | ".join(_pct(k, n) for k, n in totals) + f" | {_pct(sum(w['passed'] for w in look), len(look))} | |")
    p("| Wilson 95 % | " + " | ".join(_interval(k, n) for k, n in totals) + " | | |")

    p("\n## Outcomes from recorded evidence\n")
    p("Each answer is compared with the records placed in its own context. A fenced answer is classified")
    p("by its content; the exact grade still counts it as a failure. No answer text is published.\n")
    kinds = sorted({w["outcome"] for w in waves})
    p("| Family | " + " | ".join(f"`{k}`" for k in kinds) + " |")
    p("|---|" + "---:|" * len(kinds))
    for f in families:
        tally = Counter(w["outcome"] for w in waves if w["family"] == f)
        p(f"| `{f}` | " + " | ".join(str(tally[k]) for k in kinds) + " |")

    p("\n### Wrong values by target depth\n")
    p("For single-key answers whose value was not the expected one: the target depth of the record")
    p("that holds the returned value.\n")
    p("| Family | Target depth | Waves | Outcome | Depth of the returned record |")
    p("|---|---:|---:|---|---|")
    for f in ("lookup", "absent"):
        for d in sorted({w["depth"] for w in waves if w["family"] == f}):
            rows = [w for w in waves if w["family"] == f and w["depth"] == d and w["outcome"] not in ("correct", "abstained")]
            for kind, group in sorted(Counter(w["outcome"] for w in rows).items()):
                where = Counter(w["chosen_record_depth"] for w in rows if w["outcome"] == kind)
                p(f"| `{f}` | {d} % | {group} | `{kind}` | "
                  + ", ".join(f"{k} % ×{v}" for k, v in sorted(where.items())) + " |")

    p("\n## Latency and throughput (medians)\n")
    p("| Window | Waves | Prompt tokens | TTFT s | Prefill tok/s | Server decode tok/s |")
    p("|---|---:|---:|---:|---:|---:|")
    for x in windows:
        rows = [w for w in waves if w["window"] == x]
        p(f"| {_k(x)} | {len(rows)} | {_median([w['prompt_tokens'] for w in rows]):.0f} | "
          f"{_median([w['ttft_s'] for w in rows]):.2f} | {_median([w['prefill_tps'] for w in rows]):.0f} | "
          f"{_median([w['server_decode_tps'] for w in rows]):.0f} |")

    s, integ, idle, exc = record["sensor"], record["integration"], record["idle"], record["excursions"]
    p("\n## GPU energy estimate\n")
    p(f"Sensor `{s['name']}` on device `{s['device']}`, read every {s['interval_s']} s in {s['unit']}s "
      f"({s['samples']} samples, median step {s['step_ms']['median']:.1f} ms, maximum {s['step_ms']['maximum']:.1f} ms). "
      f"Configured power cap {s['power_cap_w']:.0f} W, read from `power1_cap`. "
      "These are estimates from the GPU's own telemetry, not externally calibrated electrical measurements. "
      "Whole-server consumption was not measured.\n")
    p(f"Independent recomputation agrees with the collector on {integ['waves']} waves; "
      f"maximum relative difference {integ['max_relative_difference']:.1e}. "
      f"Idle reference: median {idle['median_w']:.1f} W over {idle['samples']} samples ({idle['rule']}).\n")
    total_j = math.fsum(w["energy_j"] for w in waves)
    inc_j = math.fsum(w["incremental_j"] for w in waves)
    valid = sum(w["valid"] for w in waves)
    passed = sum(w["passed"] for w in waves)
    tokens = sum(w["prompt_tokens"] for w in waves)
    p("| Quantity | Value |")
    p("|---|---:|")
    p(f"| Total GPU energy over request intervals | {total_j:.0f} J · {_wh(total_j)} Wh |")
    p(f"| Incremental over idle reference | {inc_j:.0f} J · {_wh(inc_j)} Wh |")
    p(f"| Per valid request ({valid}) | {_wh(total_j / valid)} Wh |")
    p(f"| Per correct answer ({passed}), failed attempts included | {_wh(total_j / passed)} Wh |")
    p(f"| Per 1,000 input tokens | {1000 * total_j / tokens:.2f} J |")
    p(f"| Whole-server energy | not measured |")

    p("\n### By window\n")
    p("| Window | Waves | Energy J | Mean power W | J / 1,000 input tokens | Exact | Semantic | Wh / correct |")
    p("|---|---:|---:|---:|---:|---:|---:|---:|")
    for x in windows:
        rows = [w for w in waves if w["window"] == x]
        j = math.fsum(w["energy_j"] for w in rows)
        secs = math.fsum(w["seconds"] for w in rows)
        k = sum(w["passed"] for w in rows)
        p(f"| {_k(x)} | {len(rows)} | {j:.0f} | {j / secs:.1f} | "
          f"{1000 * j / sum(w['prompt_tokens'] for w in rows):.2f} | {_pct(k, len(rows))} | "
          f"{_pct(sum(w['semantic'] for w in rows), len(rows))} | {_wh(j / k) if k else 'n/a'} |")

    p("\n### By family\n")
    p("| Family | Waves | Energy J | Wh | Wh / valid request | Exact | Wh / correct |")
    p("|---|---:|---:|---:|---:|---:|---:|")
    for f in families:
        rows = [w for w in waves if w["family"] == f]
        j = math.fsum(w["energy_j"] for w in rows)
        k = sum(w["passed"] for w in rows)
        p(f"| `{f}` | {len(rows)} | {j:.0f} | {_wh(j)} | {_wh(j / sum(w['valid'] for w in rows))} | "
          f"{_pct(k, len(rows))} | {_wh(j / k) if k else 'not computed: no correct answers'} |")

    p("\n### Samples above the configured cap\n")
    run, run10 = exc["longest_run_above_cap"], exc["longest_run_above_cap_plus_10w"]
    p(f"{exc['samples_above_cap']} of {s['samples']} samples ({100 * exc['fraction_above_cap']:.1f} %) exceed "
      f"{s['power_cap_w']:.0f} W; peak {exc['peak_w']:.0f} W. The longest consecutive run above the cap spans "
      f"{run[0]} samples ({run[1]:.1f} s); above cap + 10 W, {run10[0]} samples ({run10[1]:.1f} s). "
      "The recording does not establish a cause.\n")

    h, a = record["host"], record["activity"]
    p("## Host and isolation\n")
    p(f"- Swap free during the run: {h['min_swap_free_bytes'] / 2**20:.1f}–{h['max_swap_free_bytes'] / 2**20:.1f} MiB. "
      f"Minimum available RAM {h['min_mem_available_bytes'] / 1e9:.1f} GB. "
      f"Peak VRAM used {h['max_vram_used_bytes'] / 1e9:.1f} of {h['vram_total_bytes'] / 1e9:.1f} GB.")
    p(f"- Server queue samples: at most {a['max_in_flight_in_waves']} request in flight during waves and "
      f"{a['max_in_flight_between_waves']} between waves ({a['between_samples']} samples). "
      "Sampling at 4 Hz can miss short requests, so this does not establish exclusive use.")
    return "\n".join(out) + "\n"


def _write(directory, waves, record):
    directory.mkdir(parents=True, exist_ok=False)
    with (directory / "waves.jsonl").open("x", encoding="utf-8") as file:
        for w in waves:
            file.write(json.dumps(w, sort_keys=True) + "\n")
    (directory / "audit.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("audit", help="read a closed run and write sanitized rows to a new directory")
    a.add_argument("run", type=Path)
    a.add_argument("--corpus", required=True, type=Path)
    a.add_argument("--out", required=True, type=Path)
    b = sub.add_parser("analyze", help="print the public tables from waves.jsonl and audit.json")
    b.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "audit":
        _write(args.out, *audit(args.run, args.corpus))
    else:
        print(analyze(args.directory), end="")


if __name__ == "__main__":
    main()
