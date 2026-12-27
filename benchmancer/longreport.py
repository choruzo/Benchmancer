"""Recompute LongServe metrics solely from a frozen run directory."""
from __future__ import annotations

import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from .configs import wilson
from .longcases import Case, DEPTHS, VERSION, canonical, grade, sha
from .longhttp import validate
from .longprobe import resources

TERMINAL = ("ok", "truncated", "empty", "unexpected_tool")


def _submitted(row):
    # Older, fully observed responses lack the client-side write flag.
    return row.get("submitted", row["status"] in TERMINAL or bool(row.get("finish")))


def quantiles(values):
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return {"n": 0}
    out = {f"p{p}": xs[math.ceil(p * len(xs) / 100) - 1] for p in (50, 95, 99)}
    return dict(out, n=len(xs), maximum=xs[-1], exploratory_p95=len(xs) < 200, exploratory_p99=len(xs) < 1000)


def ratio(num, denom):
    return num / denom if num is not None and denom and denom > 0 else None


def session_metrics(row):
    measured = row["status"] in TERMINAL
    t = row.get("timings", {}) if measured else {}
    start = row["start_ns"]
    duration = (row["end_ns"] - start) / 1e9
    first, visible = row.get("first_ns"), row.get("visible_ns")
    output = row.get("usage", {}).get("completion_tokens") if measured else None
    # Tintero may use the native generated count as the numerator of its own
    # rate. Keep it separate from the independently derived HTTP token rate.
    reported = t.get("predicted_per_second")
    if type(reported) not in (float, int) or not 0 <= reported < math.inf:
        reported = None
    return dict(rid=row["rid"], seconds=duration, submitted=_submitted(row),
                ttft_s=(first - start) / 1e9 if first is not None else None,
                visible_s=(visible - start) / 1e9 if visible is not None else None,
                prefill_tps=ratio(1000 * t["prompt_n"], t["prompt_ms"]) if t.get("prompt_n") else None,
                server_decode_tps=reported, output_tokens=output,
                completion_per_decode_s=ratio(output, t["predicted_ms"]/1000) if t.get("predicted_ms") else None,
                request_valid=row["status"] == "ok" and row["cache_expected"],
                throughput_tps=ratio(output, duration), status=row["status"], passed=row["score"]["passed"],
                cache_tokens=t.get("cache_n"), acceptance=ratio(t.get("draft_n_accepted"), t.get("draft_n")))


def group_metrics(group, rows, samples, activity, interval):
    if not rows:
        return dict(id=group["id"], status=group["status"], valid=False, attempted=0,
                    individual_passed=0, passed=0, sessions=[])
    start, end = min(r["start_ns"] for r in rows), max(r["end_ns"] for r in rows)
    seconds = (end - start) / 1e9
    sessions = [session_metrics(r) for r in rows]
    valid = (group["status"] == "complete" and len(rows) == group["sessions"] and seconds > 0
             and all(r["status"] == "ok" and r["cache_expected"] for r in rows))
    completed = sum(r["status"] == "ok" for r in rows)
    individual = sum(r["score"]["passed"] for r in rows)
    successes = individual if valid else 0
    tokens = sum(s["output_tokens"] or 0 for s in sessions)
    rates = [s["throughput_tps"] or 0 for s in sessions]
    result = dict(id=group["id"], status=group["status"], sessions=sessions, valid=valid, seconds=seconds,
                  completed=completed, passed=successes, individual_passed=individual,
                  attempted=sum(s["submitted"] for s in sessions), output_tokens=tokens,
                  aggregate_tps=ratio(tokens, seconds) if valid else None,
                  correct_tasks_s=ratio(successes, seconds) if valid else None,
                  start_skew_s=(max(r["start_ns"] for r in rows) - start) / 1e9,
                  # Keep report digests stable across the change to float sum() in Python 3.12.
                  jain=ratio(math.fsum(rates)**2, len(rates)*math.fsum(x*x for x in rates)) if valid else None,
                  serving=group.get("serving"), load=group.get("load"), cache=group["cache"])
    if interval:
        observation_end = group.get("drain_end_ns", end)
        res = resources(samples, activity, start, observation_end, interval)
        res["interval_s"] = (observation_end - start) / 1e9
        res.update(joules_output_token=ratio(res["energy_j"], tokens) if valid else None,
                   joules_correct_task=ratio(res["energy_j"], successes) if valid else None)
        result["resources"] = res
    return result


def _index(rows, key):
    out = {}
    for row in rows:
        if row[key] in out:
            raise ValueError(f"duplicate {key} {row[key]}")
        out[row[key]] = row
    return out


def _read(directory, name):
    with (directory / (name + ".jsonl")).open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def _check(row, case, events, cancellation=None):
    if row["group"] != case["group"] or row["case_id"] != case["case_id"] or row["session"] != case["session"]:
        raise ValueError("case/request identity mismatch")
    p, target = case["prompt_n"], case["window"] - case["reserve"]
    if type(p) is not int or p <= 0 or not 0 <= target - p < 0.005 * target:
        raise ValueError("outside length tolerance")
    if not case["evidence"] or any(abs(a["target"] - 100 * a["token"] / p) > 1 for a in case["evidence"]):
        raise ValueError("outside depth tolerance")
    start, end = row["start_ns"], row["end_ns"]
    if type(start) is not int or type(end) is not int or not 0 <= start <= end:
        raise ValueError("invalid request interval")
    status = row["status"]
    if "submitted" not in row and status not in TERMINAL:
        raise ValueError("ambiguous failed submission")
    if type(_submitted(row)) is not bool or not isinstance(row["text"], str):
        raise ValueError("invalid submission or text")
    if any(row.get(k) is not None and type(row[k]) is not int for k in ("first_ns", "last_ns", "visible_ns")):
        raise ValueError("invalid event timestamp")
    if not _submitted(row):
        if (events or row["text"] or row.get("usage") or row.get("timings") or row.get("finish")
                or status not in ("barrier_timeout", "timeout", "infrastructure")):
            raise ValueError("response without a submission")
    elif status == "barrier_timeout" or start == end:
        raise ValueError("invalid submitted interval")

    # Failed streams can end at any prefix of a legal trace. They still
    # contribute elapsed time and must pass the same clock and payload checks.
    last, offset, visible, payload = start, 0, None, []
    visible_parts = 0
    finished = done = False
    for when, kind, size in events:
        if type(when) is not int or not last <= when <= end:
            raise ValueError("non-monotonic event trace")
        last = when
        if type(size) is not int or size < 0 or done or (finished and kind != "done"):
            raise ValueError("invalid event sequence")
        if kind in ("content", "reasoning_content", "tool_calls"):
            if not size:
                raise ValueError("empty generation event")
            payload.append(when)
            if kind == "content":
                if row["text"][offset:offset+size].strip():
                    visible_parts += 1
                    if visible is None:
                        visible = when
                offset += size
        elif kind == "finish" and size == 0:
            finished = True
        elif kind == "done" and size == 0 and finished:
            done = True
        elif kind != "progress" or size > p:
            raise ValueError("invalid event")
    if row.get("first_ns") != (payload[0] if payload else None) or row.get("last_ns") != (payload[-1] if payload else None):
        raise ValueError("inconsistent delta timestamps")
    if offset != len(row["text"]) or row.get("visible_ns") != visible:
        raise ValueError("inconsistent visible content")
    if finished != (row.get("finish") is not None) or row["truncated"] is not (row.get("finish") == "length"):
        raise ValueError("inconsistent finish")
    if not finished and (row.get("usage") or row.get("timings")):
        raise ValueError("counters before finish")
    if status in TERMINAL and not done:
        raise ValueError("incomplete events")
    if done and status != "timeout" and validate(row, p, case["reserve"]) != status:
        raise ValueError("usage does not match rendered tokens")
    if status == "client_cancel":
        if finished or not events or row["session"] != 0:
            raise ValueError("invalid cancellation")
        _, kind, amount = events[-1]
        if not ((cancellation == "prefill" and kind == "progress" and 0 < amount < p)
                or (cancellation == "decode" and kind == "content" and visible_parts == 3)):
            raise ValueError("missing cancellation trigger")


def summarize(directory):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != VERSION:
        raise ValueError("wrong protocol")
    plan = _index(manifest["plan"], "id")
    groups = _index(_read(directory, "groups"), "id")
    cases = _index(_read(directory, "cases"), "rid")
    rows = _index(_read(directory, "requests"), "rid")
    traces = _index(_read(directory, "events"), "rid")
    if rows.keys() != traces.keys() or rows.keys() != cases.keys() or not groups.keys() <= plan.keys():
        raise ValueError("orphaned records")
    samples, activity, interval = [], [], None
    if manifest["sensors"]:
        samples, activity = _read(directory, "resource-samples"), _read(directory, "activity")
        interval = manifest["sensors"]["interval_s"]
        if type(interval) not in (int, float) or not 0.02 <= interval <= 5:
            raise ValueError("invalid sampling interval")
    sample_ns = [r["ns"] for r in samples]
    activity_ns = [r["ns"] for r in activity]
    if (any(type(t) is not int or t < 0 for seq in (sample_ns, activity_ns) for t in seq)
            or any(b <= a for seq in (sample_ns, activity_ns) for a, b in zip(seq, seq[1:]))):
        raise ValueError("non-monotonic resource trace")
    by_group = defaultdict(list)
    previous = dict(zip(list(plan)[1:], plan))
    canaries = {c["expected"]["receipt"] for c in cases.values() if "receipt" in c["expected"]}
    for rid, row in rows.items():
        case = cases[rid]
        if row["group"] not in groups:
            raise ValueError("unclosed group")
        spec = plan[row["group"]]
        _check(row, case, traces[rid]["events"], spec.get("cancel"))
        identity = Case(**{key: case[key] for key in Case.__annotations__})
        if (rid != f'{manifest["run_id"]}/{row["group"]}/{row["session"]}'
                or not 0 <= row["session"] < spec["sessions"] or identity.key != case["case_id"]
                or any(case[k] != spec[k] for k in ("window", "reserve", "family", "seed", "depth", "lang",
                                                     "split", "shared", "turn"))):
            raise ValueError("case does not match plan")
        if spec.get("boundary") is not None:
            if (case["evidence"][0]["token"] != spec["boundary"] or
                    (spec["turn"] and groups[row["group"]]["previous_prefix"] != spec["boundary"])):
                raise ValueError("misaligned edit")
            offset = case.get("alignment_offset")
            if type(offset) is not int or not 0 <= offset < 8:
                raise ValueError("invalid alignment offset")
            if spec["turn"]:
                earlier = previous.get(row["group"])
                sibling = cases.get(f'{manifest["run_id"]}/{earlier}/0')
                if not sibling or sibling.get("alignment_offset") != offset:
                    raise ValueError("different source offsets in edit pair")
        score = grade(row["text"], case["expected"], canaries - {case["expected"].get("receipt")},
                      explain=case["family"] == "diagnose")
        if (any(row["score"][k] != v for k, v in score.items())
                or (score["foreign_canary"] and groups[row["group"]]["status"] == "complete")):
            raise ValueError(f"foreign canary or inconsistent score for {rid}")
        policy = groups[row["group"]]["cache"]
        cache_n = row["timings"].get("cache_n")
        match = policy == "observe" or (type(cache_n) is int and (
            (policy == "cold" and cache_n == 0) or (policy == "warm" and cache_n >= 0.8 * case["prompt_n"])))
        if row["cache_expected"] != match or row["score"]["passed"] != (score["strict"] and match and row["status"] == "ok"):
            raise ValueError(f"inconsistent pass for {rid}")
        by_group[row["group"]].append(row)
    summaries, cells, retrieval = [], defaultdict(list), defaultdict(dict)
    planned_seeds, invalid, unsent = defaultdict(set), Counter(), Counter()
    for name, spec in plan.items():
        g = groups.get(name, dict(spec, status="not_run"))
        if any(g[k] != v for k, v in spec.items()):
            raise ValueError("group does not match plan")
        members = by_group[name]
        if members and len(members) != g["sessions"]:
            raise ValueError("missing request")
        if not members and g["status"] not in ("not_run", "context_limit", "preparation_failed"):
            raise ValueError("group has no requests")
        if name in groups and (g.get("run_id") != manifest["run_id"] or g["status"] == "not_run"):
            raise ValueError("invalid group identity or closure")
        if g["status"] == "client_cancel" and not any(r["status"] == "client_cancel" for r in members):
            raise ValueError("group has no cancelled request")
        if g["status"] == "complete":
            if (g["history"] != "ok" or g["guard_events"] or g.get("cancel") or
                    any(not r["cache_expected"] or r["status"] not in TERMINAL for r in members)):
                raise ValueError("invalid completed group")
        if members:
            start = min(r["start_ns"] for r in members)
            end = max(r["end_ns"] for r in members)
            if (g.get("start_ns"), g.get("end_ns")) != (start, end):
                raise ValueError("group boundaries do not match requests")
            until = g.get("drain_end_ns", end)
            if type(until) is not int or until < end or (not g.get("cancel") and until != end):
                raise ValueError("invalid drain interval")
            sensors = samples[max(0, bisect_left(sample_ns, start)-1):bisect_right(sample_ns, until)+1]
            queue = activity[bisect_left(activity_ns, start):bisect_right(activity_ns, until)]
        else:
            sensors = queue = []
        stats = group_metrics(g, members, sensors, queue, interval)
        summaries.append(stats)
        key = (g["block"], g["window"], g["sessions"], g["cache"], g["lang"], g["family"], g["split"])
        cells[key].append((stats, members))
        if (g["family"] == "lookup" and g["split"] == "eval" and g["sessions"] == 1
                and g["cache"] == "cold" and g["depth"] in DEPTHS):
            position = g["window"], g["lang"], g["depth"]
            planned_seeds[position].add(g["seed"])
            seeds = retrieval[position]
            if stats["attempted"]:
                # Count a cut or invalid response as a failed attempt. Repeated
                # measurements of the same seed cannot outvote a failed one.
                invalid[position] += not stats["valid"]
                seeds[g["seed"]] = seeds.get(g["seed"], True) and stats["valid"] and bool(stats["passed"])
            else:
                unsent[position] += 1
    counts = []
    for (window, language, depth), seeds in sorted(retrieval.items()):
        n, passed = len(seeds), sum(seeds.values())
        position = window, language, depth
        planned = len(planned_seeds[position])
        bounds = wilson(passed, n) if n else None
        counts.append(dict(window=window, lang=language, depth=depth, unique_seeds=n, passed=passed,
                           planned_seeds=planned, invalid_attempts=invalid[position],
                           unsent_waves=unsent[position], wilson95=bounds,
                           sufficient=n == planned and n >= 30 and not invalid[position] and not unsent[position]
                           and bounds[0] >= 0.8))
    return dict(run_id=manifest["run_id"], version=VERSION, plan_sha256=sha(canonical(manifest["plan"])),
                status_counts=dict(Counter(r["status"] for r in rows.values())),
                missing_groups=sorted(plan.keys() - groups.keys()), groups=summaries, lookup_by_depth=counts,
                cells=[cell_summary(k, v) for k, v in sorted(cells.items())])


def cell_summary(key, attempts):
    block, window, concurrency, cache, lang, family, split = key
    valid = [s for s, _ in attempts if s.get("valid")]
    sessions = [r for s in valid for r in s["sessions"]]
    all_rows = [r for _, rows in attempts for r in rows if _submitted(r)]
    accepted, offered = (sum(r["timings"].get(k, 0) for s, rows in attempts if s.get("valid") for r in rows)
                         for k in ("draft_n_accepted", "draft_n"))
    observed_a, observed_n = (sum(r["timings"].get(k, 0) for r in all_rows if r["status"] in TERMINAL)
                              for k in ("draft_n_accepted", "draft_n"))
    passed = sum(s.get("individual_passed", 0) for s, _ in attempts)
    data = dict(block=block, window=window, concurrency=concurrency, cache=cache, lang=lang, family=family,
                split=split, planned=len(attempts), valid_groups=len(valid), attempts=len(all_rows),
                planned_requests=concurrency*len(attempts), individual_passed=passed,
                individual_pass_rate=ratio(passed, len(all_rows)),
                observed_seconds=quantiles(r["seconds"] for s, _ in attempts for r in s["sessions"] if r["submitted"]),
                observed_draft_accepted=observed_a, observed_draft_offered=observed_n,
                observed_acceptance=ratio(observed_a, observed_n),
                passed=sum(s.get("passed", 0) for s, _ in attempts),
                truncated=sum(bool(r.get("truncated")) for r in all_rows), draft_accepted=accepted,
                draft_offered=offered, acceptance=ratio(accepted, offered),
                aggregate_tps=quantiles(s["aggregate_tps"] for s in valid))
    for k in ("seconds", "ttft_s", "visible_s", "prefill_tps", "server_decode_tps", "completion_per_decode_s",
              "throughput_tps"):
        data[k] = quantiles(s[k] for s in sessions)
    return data
