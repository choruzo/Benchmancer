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
import hashlib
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

    The coverage rules follow the LongServe sensor contract: at least two
    samples inside the closed interval, one strictly outside each edge, the
    nearest inside sample within one period of each edge, and no step over
    1.5 periods from the left bracket to the right one. Status names match
    ``longprobe.resources``. Breakpoints are the edges plus every inside
    sample; power between samples is the straight line joining them.
    """
    if not start < end:
        return None, dict(inside=0, status="insufficient_samples")
    lo, hi = bisect_left(times, start), bisect_right(times, end)
    inside = times[lo:hi]
    coverage = dict(inside=len(inside))
    if lo == 0 or hi == len(times) or len(inside) < 2:
        return None, dict(coverage, status="insufficient_samples")
    steps = [b - a for a, b in zip(times[lo - 1:hi], times[lo:hi + 1])]
    coverage.update(max_step_ms=max(steps) / 1e6,
                    edge_ms=max(inside[0] - start, end - inside[-1]) / 1e6)
    if inside[0] - start > period_ns or end - inside[-1] > period_ns:
        return None, dict(coverage, status="edge_gap")
    if max(steps) > 1.5 * period_ns:
        return None, dict(coverage, status="gap")
    points = [start, *(t for t in inside if start < t < end), end]
    values = [power_at(times, watts, t) for t in points]
    joules = math.fsum((b - a) * (pa + pb) / 2 for a, b, pa, pb in zip(points, points[1:], values, values[1:])) / 1e9
    return joules, dict(coverage, status="ok")


def integrate_hold(times, watts, start, end):
    """Sensitivity check: hold each sample's value until the next sample (zero-order hold)."""
    lo = bisect_right(times, start) - 1
    points = [start, *(t for t in times[lo + 1:bisect_left(times, end)]), end]
    return math.fsum((b - a) * watts[bisect_right(times, a) - 1] for a, b in zip(points, points[1:])) / 1e9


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


def _unique(pairs):
    """Reject duplicate keys, as longcases.grade does."""
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _json(text):
    try:
        answer = json.loads(text, object_pairs_hook=_unique)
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


def _dropped(value, wanted):
    """The expected value with its letter prefix removed, as returned by some models."""
    return isinstance(value, str) and len(wanted) > 1 and value == wanted[1:] and wanted[0].isalpha()


def classify(family, text, records, expected, asked, chosen=None):
    """Name the failure from recorded evidence. Never reads the grader's verdict.

    Values are compared with the REF records of the case only, not with the
    background documents, hence ``value_not_in_records``. For single-key
    families, ``chosen[0]`` receives the target depth of the record whose
    value was returned.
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
        if _dropped(value, expected["key"]):
            return "prefix_dropped"
        for position, _, block in records:
            ticket, env, key = REGISTRY.search(block).groups()
            if key == value:
                chosen[0] = position
                if ticket == asked:
                    return "same_ticket_wrong_environment"
                if ticket == asked + "-archive":
                    return "near_match_suffix_archive"
                if ticket == asked + "-B":
                    return "near_match_suffix_B"
                return "other_record"
        return "value_not_in_records"
    if family.startswith("multi"):
        debug = {}
        for _, _, block in records:
            name, _, wrong = RELEASE.search(block).groups()
            debug[name] = wrong
        kinds = Counter("ok" if answer[k] == v else "debug_value" if answer[k] == debug[k]
                        else "prefix_dropped" if _dropped(answer[k], v) else "value_not_in_records"
                        for k, v in expected.items())
        for kind in ("value_not_in_records", "debug_value", "prefix_dropped"):
            if kinds[kind]:
                return kind
        return "correct"
    raise ValueError(f"no taxonomy for {family}")


def _read(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def audit(run, corpus, receipt=None):
    """Return (waves, record) from a closed collection. Opens files read-only."""
    run = Path(run)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    waves, record = audit_records(
        manifest, summarize(run), _read(run / "cases.jsonl"), _read(run / "requests.jsonl"),
        _read(run / "resource-samples.jsonl"), _read(run / "activity.jsonl"), Corpus(corpus).facts)
    record["provenance"] = dict(tool="benchmancer.sweep_audit", tool_sha256=_digest(__file__),
                                receipt_sha256=_digest(receipt) if receipt else None,
                                receipt=json.loads(Path(receipt).read_text(encoding="utf-8")) if receipt else None)
    if receipt:
        signed = record["provenance"]["receipt"]
        if (signed["plan_sha256"] != record["plan_sha256"] or signed["corpus_sha256"] != manifest["corpus_sha256"]
                or any(_digest(run / name) != digest for name, digest in signed["files"].items())):
            raise ValueError("receipt does not match this run")
    return waves, record


def audit_records(manifest, summary, cases, requests, samples, activity, facts):
    """Cross-check collector output against raw rows. Raises on any disagreement."""
    collector = {g["id"]: g for g in summary["groups"]}
    cases = {r["group"]: r for r in cases}
    requests = {r["group"]: r for r in requests}
    period = manifest["sensors"]["interval_s"] * 1e9
    times = [s["ns"] for s in samples]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("non-monotonic samples")
    microwatts = [s.get("gpu_power_uw") for s in samples]
    if any(type(uw) is not int for uw in microwatts):
        raise ValueError("no_sensor: missing power samples")
    watts = [uw / 1e6 for uw in microwatts]
    cap = manifest["sensors"]["power_cap_uw"] / 1e6

    plan = manifest["plan"]
    if any(w["sessions"] != 1 for w in plan) or len(requests) != len(plan):
        raise ValueError("the audit covers single-session waves only")
    spans = sorted((requests[w["id"]]["start_ns"], requests[w["id"]]["end_ns"]) for w in plan)
    if any(b[0] <= a[1] for a, b in zip(spans, spans[1:])):
        raise ValueError("overlapping waves")
    first, last = spans[0][0], spans[-1][1]
    # Idle references come from the padding before and after the sweep. The
    # gaps between waves are far shorter than a second and hold no idle data.
    before = [w for t, w in zip(times, watts) if t < first - 1e9]
    after = [w for t, w in zip(times, watts) if t > last + 1e9]
    if not before or not after:
        raise ValueError("no idle reference before or after the sweep")
    idle = dict(before=statistics.median(before), after=statistics.median(after))
    gaps = [(b[0] - a[1]) / 1e6 for a, b in zip(spans, spans[1:])]

    act_times = [a["ns"] for a in activity]
    def between_waves(t):
        i = bisect_right(spans, (t, math.inf))
        return 0 < i < len(spans) and spans[i - 1][1] < t < spans[i][0]
    waves, diffs, hold = [], [], []
    for spec in plan:
        wid = spec["id"]
        row, case, g = requests[wid], cases[wid], collector[wid]
        s = g["sessions"][0]
        start, end = row["start_ns"], row["end_ns"]
        joules, cover = integrate(times, watts, start, end, period)
        theirs = g["resources"]["energy_j"]
        if cover["status"] != g["resources"]["energy_status"]:
            raise ValueError(f"coverage disagreement for {wid}")
        if joules is None:
            raise ValueError(f"energy unavailable for {wid}: {cover['status']}")
        if abs(joules - theirs) > 1e-9 * theirs:
            raise ValueError(f"energy disagreement for {wid}")
        diffs.append(abs(joules - theirs) / theirs)
        held = integrate_hold(times, watts, start, end)
        hold.append(held)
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
            instance=f"{spec['family']}-d{spec['depth']}-s{spec['seed']}",
            completion_tokens=row["usage"]["completion_tokens"], status=row["status"], submitted=s["submitted"],
            valid=g["valid"], passed=bool(g["passed"]), strict=row["score"]["strict"],
            semantic=row["score"]["content"], f1=round(row["score"]["f1"], 6), truncated=row["truncated"],
            outcome=outcome, fenced=wrapped, chosen_record_depth=chosen[0],
            seconds=round(s["seconds"], 6), ttft_s=round(s["ttft_s"], 6),
            prefill_tps=round(s["prefill_tps"], 3), server_decode_tps=s["server_decode_tps"],
            cache_tokens=t.get("cache_n"), energy_j=theirs, energy_j_independent=joules, energy_j_hold=held,
            energy_status=g["resources"]["energy_status"], mean_w=joules / s["seconds"],
            incremental_j_before=joules - idle["before"] * s["seconds"],
            incremental_j_after=joules - idle["after"] * s["seconds"], samples=cover["inside"],
            max_step_ms=round(cover["max_step_ms"], 3), samples_above_cap=sum(w > cap for w in watts[lo:hi]),
            peak_w=max(watts[lo:hi]), max_in_flight=max((activity[i]["in_flight"] for i in range(a0, a1)), default=None)))

    inter = [activity[i]["in_flight"] for i, t in enumerate(act_times) if between_waves(t)]
    outside = [a["in_flight"] for a, t in zip(activity, act_times) if t < first or t > last]
    above = [w > cap for w in watts]
    steps = [(b - a) / 1e6 for a, b in zip(times, times[1:])]
    total = math.fsum(w["energy_j"] for w in waves)
    record = dict(
        schema=SCHEMA, run_id=manifest["run_id"], protocol=manifest["version"], plan_sha256=summary["plan_sha256"],
        corpus_sha256=manifest["corpus_sha256"],
        sensor=dict(name=manifest["sensors"]["power"], device=manifest["sensors"]["device"],
                    power_cap_w=cap, interval_s=manifest["sensors"]["interval_s"], unit="microwatt",
                    samples=len(samples), all_whole_watts=all(uw % 1_000_000 == 0 for uw in microwatts),
                    step_ms=dict(median=statistics.median(steps), maximum=max(steps)),
                    span_s=(times[-1] - times[0]) / 1e9),
        integration=dict(waves=len(diffs), max_relative_difference=max(diffs),
                         method="trapezoid over the request interval, edges linearly interpolated",
                         hold_total_relative_difference=(math.fsum(hold) - total) / total),
        idle=dict(before_w=idle["before"], before_samples=len(before), after_w=idle["after"],
                  after_samples=len(after), rule="samples more than 1 s before the first or after the last request",
                  gap_between_waves_ms=dict(minimum=min(gaps), median=statistics.median(gaps), maximum=max(gaps))),
        excursions=dict(samples_above_cap=sum(above), fraction_above_cap=sum(above) / len(above),
                        peak_w=max(watts), longest_run_above_cap=_runs(above, times),
                        longest_run_above_cap_plus_10w=_runs([w > cap + 10 for w in watts], times)),
        activity=dict(samples=len(activity), max_in_flight_in_waves=max(w["max_in_flight"] or 0 for w in waves),
                      inter_wave_samples=len(inter), max_in_flight_between_waves=max(inter, default=None),
                      before_after_samples=len(outside), max_in_flight_before_after=max(outside, default=None)),
        host=dict(min_swap_free_bytes=min(s["SwapFree"] for s in samples),
                  max_swap_free_bytes=max(s["SwapFree"] for s in samples),
                  max_server_swap_bytes=max(s.get("VmSwap") or 0 for s in samples),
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
    # Round outward so a bound never appears to cross a gate it misses.
    lo, hi = wilson(k, n)
    return f"[{math.floor(1000 * lo) / 10:.1f} %, {math.ceil(1000 * hi) / 10:.1f} %]"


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
    p("Each cell holds three distinct seeds. A depth row repeats its three instances at every window,")
    p("so its 15 observations are not independent and no interval is given for it. Each window column")
    p("holds 15 distinct instances; its Wilson 95 % interval is in the last row.\n")
    p("| Depth | " + " | ".join(_k(x) for x in windows) + " | Total |")
    p("|---|" + "---:|" * (len(windows) + 1))
    look = [w for w in waves if w["family"] == "lookup"]
    for d in sorted({w["depth"] for w in look}):
        cells = [[w for w in look if w["depth"] == d and w["window"] == x] for x in windows]
        k, n = sum(w["passed"] for w in look if w["depth"] == d), sum(w["depth"] == d for w in look)
        p(f"| {d} % | " + " | ".join(_pct(sum(w["passed"] for w in cell), len(cell)) for cell in cells)
          + f" | {_pct(k, n)} |")
    totals = [(sum(w["passed"] for w in look if w["window"] == x), sum(w["window"] == x for w in look)) for x in windows]
    p("| Total | " + " | ".join(_pct(k, n) for k, n in totals) + f" | {_pct(sum(w['passed'] for w in look), len(look))} |")
    p("| Wilson 95 % | " + " | ".join(_interval(k, n) for k, n in totals) + " | |")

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
      "The sensor's internal averaging window is not recorded. Whole-server consumption was not measured.\n")
    gap = idle["gap_between_waves_ms"]
    p(f"A second implementation of the same method (trapezoids, edges interpolated) agrees with the collector "
      f"on {integ['waves']} waves; maximum relative difference {integ['max_relative_difference']:.1e}. "
      "This checks the arithmetic, not the method. Holding each sample until the next one instead changes the "
      f"total by {100 * integ['hold_total_relative_difference']:+.2f} %. Waves follow each other after "
      f"{gap['minimum']:.0f}–{gap['maximum']:.0f} ms (median {gap['median']:.0f} ms), so an averaging sensor "
      "spreads energy across neighbouring waves; per-wave figures for short waves are the least robust.\n")
    p(f"Idle references: {idle['before_w']:.1f} W before the sweep ({idle['before_samples']} samples) and "
      f"{idle['after_w']:.1f} W after it ({idle['after_samples']} samples); {idle['rule']}. "
      "There is no idle period between waves. Incremental energy is given for both references.\n")
    total_j = math.fsum(w["energy_j"] for w in waves)
    inc = sorted(math.fsum(w[k] for w in waves) for k in ("incremental_j_before", "incremental_j_after"))
    valid = sum(w["valid"] for w in waves)
    passed = sum(w["passed"] for w in waves)
    semantic = sum(w["semantic"] for w in waves)
    tokens = sum(w["prompt_tokens"] for w in waves)
    p("| Quantity | Value |")
    p("|---|---:|")
    p(f"| Total GPU energy over request intervals | {total_j:.0f} J · {_wh(total_j)} Wh |")
    p(f"| Incremental over the idle references | {inc[0]:.0f}–{inc[1]:.0f} J · {_wh(inc[0])}–{_wh(inc[1])} Wh |")
    p(f"| Per valid request ({valid}) | {_wh(total_j / valid)} Wh |")
    p(f"| Per exact correct answer ({passed}), failed attempts included | {_wh(total_j / passed)} Wh |")
    p(f"| Per semantic correct answer ({semantic}), failed attempts included | {_wh(total_j / semantic)} Wh |")
    p(f"| Per 1,000 input tokens | {1000 * total_j / tokens:.2f} J |")
    p(f"| Whole-server energy | not measured |")

    def per(j, k):
        return _wh(j / k) if k else "n/a"

    p("\n### By window\n")
    p("| Window | Waves | Energy J | Per wave J (min–max) | Mean power W | J / 1,000 input tokens | Exact | Semantic | Wh / exact | Wh / semantic |")
    p("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for x in windows:
        rows = [w for w in waves if w["window"] == x]
        j = math.fsum(w["energy_j"] for w in rows)
        secs = math.fsum(w["seconds"] for w in rows)
        k, m = sum(w["passed"] for w in rows), sum(w["semantic"] for w in rows)
        each = [w["energy_j"] for w in rows]
        p(f"| {_k(x)} | {len(rows)} | {j:.0f} | {min(each):.0f}–{max(each):.0f} | {j / secs:.1f} | "
          f"{1000 * j / sum(w['prompt_tokens'] for w in rows):.2f} | {_pct(k, len(rows))} | "
          f"{_pct(m, len(rows))} | {per(j, k)} | {per(j, m)} |")

    p("\n### By family\n")
    p("| Family | Waves | Energy J | Wh | Wh / valid request | Exact | Semantic | Wh / exact | Wh / semantic |")
    p("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for f in families:
        rows = [w for w in waves if w["family"] == f]
        j = math.fsum(w["energy_j"] for w in rows)
        k, m = sum(w["passed"] for w in rows), sum(w["semantic"] for w in rows)
        p(f"| `{f}` | {len(rows)} | {j:.0f} | {_wh(j)} | {_wh(j / sum(w['valid'] for w in rows))} | "
          f"{_pct(k, len(rows))} | {_pct(m, len(rows))} | {per(j, k) if k else 'not computed: no correct answers'} | "
          f"{per(j, m)} |")

    p("\n### Samples above the configured cap\n")
    run, run10 = exc["longest_run_above_cap"], exc["longest_run_above_cap_plus_10w"]
    step = s["step_ms"]["maximum"] / 1000
    p(f"{exc['samples_above_cap']} of {s['samples']} samples ({100 * exc['fraction_above_cap']:.1f} %) exceed "
      f"{s['power_cap_w']:.0f} W; peak {exc['peak_w']:.0f} W. The longest run of consecutive samples above the cap "
      f"is {run[0]} samples, {run[1]:.1f}–{run[1] + 2 * step:.1f} s; above cap + 10 W, {run10[0]} samples, "
      f"{run10[1]:.1f}–{run10[1] + 2 * step:.1f} s. The recording does not establish a cause.\n")

    h, a = record["host"], record["activity"]
    p("## Host and isolation\n")
    p(f"- Swap free during the run: {h['min_swap_free_bytes'] / 2**20:.1f}–{h['max_swap_free_bytes'] / 2**20:.1f} MiB; "
      f"server process swap at most {h['max_server_swap_bytes']} bytes. "
      f"Minimum available RAM {h['min_mem_available_bytes'] / 2**30:.1f} GiB. "
      f"Peak VRAM used {h['max_vram_used_bytes'] / 2**30:.1f} of {h['vram_total_bytes'] / 2**30:.1f} GiB.")
    p(f"- Server queue samples: at most {a['max_in_flight_in_waves']} request in flight during waves, "
      f"{a['max_in_flight_between_waves']} in the gaps between waves ({a['inter_wave_samples']} samples) and "
      f"{a['max_in_flight_before_after']} before or after the sweep ({a['before_after_samples']} samples). "
      "Sampling at 4 Hz can miss short requests, so this does not establish exclusive use.")
    return "\n".join(out) + "\n"


def _write(directory, waves, record):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "waves.jsonl").open("x", encoding="utf-8") as file:
        for w in waves:
            file.write(json.dumps(w, sort_keys=True) + "\n")
    with (directory / "audit.json").open("x", encoding="utf-8") as file:
        file.write(json.dumps(record, indent=2, sort_keys=True) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("audit", help="read a closed run and write sanitized rows to a new directory")
    a.add_argument("run", type=Path)
    a.add_argument("--corpus", required=True, type=Path)
    a.add_argument("--out", required=True, type=Path)
    a.add_argument("--receipt", type=Path, help="verifier receipt to record by digest")
    b = sub.add_parser("analyze", help="print the public tables from waves.jsonl and audit.json")
    b.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "audit":
        if args.out.resolve().is_relative_to(args.run.resolve()):
            parser.error("--out must be outside the run directory")
        _write(args.out, *audit(args.run, args.corpus, args.receipt))
    else:
        print(analyze(args.directory), end="")


if __name__ == "__main__":
    main()
