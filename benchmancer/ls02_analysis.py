"""Offline LS-02 analysis of closed LongServe runs against the frozen plan.

This module is versioned apart from the frozen plan (ANALYSIS_VERSION). It is not
a collector module, so editing it changes neither run manifests nor the freeze
record. It reads files only and never contacts a server.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from .configs import mcnemar, wilson
from .longcases import ALIAS_DEFINITION, VERSION, Case, Corpus, Renderer, canonical, scenario, sha
from .longdiag import (CACHE_CHECK, CACHE_REUSE_BLOCK, PARITY, _plan_bytes, _select, base, contrasts,
                       pairs)
from .longserve import read_plan

ANALYSIS_VERSION = "ls02-analysis-4"
TERMINAL = ("ok", "truncated", "empty", "unexpected_tool")
INSTANCE_FILE = "ls02-instance.json"
# A cell whose cold waves fail the cache gate more often than this is flagged as
# invalid for quality (analysis-side limit, like PARITY["flag_excluded_fraction"]).
CELL_CACHE_MISMATCH_FRACTION = 0.10
# The same limit for requests whose group the collector did not close as "complete"
# (history_contaminated, history_unavailable, guard...), as longreport.group_metrics.
CELL_GROUP_INVALID_FRACTION = 0.10
# Contrast groups whose members are unrelated cells: no heterogeneity summary.
NO_HETEROGENEITY = ("language",)
# Non-answers. In a cell whose `live` alias is undefined they are a naming convention.
NON_ANSWERS = ("UNKNOWN", "N/A", "NA", "NONE", "NULL", "", "-", "NOTFOUND", "NOTAVAILABLE", "ABSENT", "MISSING")
NO_FREEZE_CLAIM = "exploratory (freeze not supplied)"


# --- matched rendering -------------------------------------------------------------------------------

def pair_parity(a, b, limits=PARITY):
    """Length and target-anchor differences of two rendered variants of one instance."""
    target = a["window"] - a["reserve"]
    anchor = abs(next(x["token"] for x in b["evidence"] if x["target"] == b["depth"])
                 - next(x["token"] for x in a["evidence"] if x["target"] == a["depth"]))
    prompt = b["prompt_n"] - a["prompt_n"]
    within = (a["window"] != b["window"] or (
        abs(prompt) <= limits["prompt_delta_fraction"] * target
        and anchor <= max(limits["target_anchor_delta_min"], limits["target_anchor_delta_fraction"] * target)))
    return dict(prompt_delta=prompt, target_anchor_delta=anchor, within=within)


def parity(metas, limits=PARITY):
    """Compare every variant with its base at the same instance and window."""
    groups = defaultdict(dict)
    for m in metas:
        key = (base(m["family"]), m["seed"], m["depth"], m["lang"], m["split"], m["window"])
        groups[key].setdefault(m["family"], m)
    details = []
    for key, members in sorted(groups.items()):
        ref = members.get(key[0])
        for family, other in sorted(members.items()):
            if ref is None or family == key[0]:
                continue
            anchors = {x["ref"]: x for x in ref["evidence"]}
            moved = [abs(x["token"] - anchors[x["ref"]]["token"]) for x in other["evidence"]
                     if x["ref"] in anchors and x["target"] == anchors[x["ref"]]["target"]]
            details.append(dict(pair_parity(ref, other, limits), a=key[0], b=family, seed=key[1], depth=key[2],
                                window=key[5], anchor_delta_max=max(moved, default=None),
                                same_expected=other["expected"] == ref["expected"],
                                same_sources=other["sources"] == ref["sources"],
                                source_token_delta=sum(n for _, n in other["sources"])
                                - sum(n for _, n in ref["sources"])))
    return dict(pairs=len(details), limits=limits, outside_limits=sum(not d["within"] for d in details),
                max_abs_prompt_delta=max((abs(d["prompt_delta"]) for d in details), default=None),
                max_target_anchor_delta=max((d["target_anchor_delta"] for d in details), default=None),
                identical_sources=sum(d["same_sources"] for d in details),
                oracle_mismatches=sum(not d["same_expected"] for d in details), details=details)


class ByteCodec:
    """One ID per UTF-8 byte. Checks layout and matching, never a model's token counts."""

    def text(self, text):
        return list(text.encode("utf-8"))

    def decode(self, tokens):
        return bytes(tokens).decode("utf-8", errors="replace")

    def chat(self, messages):
        return self.text("\n".join(f"{r['role']}\n{r['content']}" for r in messages))


def server_codec(url, model, deny=()):
    """The exact tokenizer of a dedicated instance, for rendering only (/tokenize,
    /detokenize, /apply-template and /metrics). Nothing is generated. Refuses the
    production port and --deny-url endpoints like `longserve run`."""
    from .longhttp import Client
    from .longserve import denied
    if denied(url, deny):
        raise ValueError("refusing a denied endpoint (production port 8086 or --deny-url)")
    client = Client(url, model, "none", 600)
    client.configure(client.json("/metrics").get("engine") or {})
    return client


def _metas(corpus, plan, codec=None, windows=None):
    renderer = Renderer(corpus, codec or ByteCodec())
    metas = []
    for w in read_plan(plan):
        if windows and w.window not in windows:
            continue
        for case in w.cases():
            metas.append(renderer.prepare(case, w.window, w.reserve).meta)
    return metas


def render(corpus, plan, codec=None, windows=None):
    return parity(_metas(corpus, plan, codec, windows))


def language_drift(metas, limits=PARITY):
    """Per cell, how far the ES rendering of an instance moves from its EN twin.

    Reports the target anchor shift in tokens and in points of the window, the
    largest shift of any evidence anchor, the prompt length difference, whether the
    answer key and the ordered list of repository excerpts are identical, and how many
    filler tokens the renderer removed to absorb the longer translated instructions.
    """
    twins = defaultdict(dict)
    for m in metas:
        twins[(m["family"], m["window"], m["depth"], m["seed"], m["split"])][m["lang"]] = m
    cells_out, orphans = defaultdict(list), []
    for (family, window, depth, seed, split), pair in sorted(twins.items()):
        if not {"en", "es"} <= set(pair):
            orphans.append(dict(family=family, window=window, depth=depth, seed=seed, split=split, langs=sorted(pair)))
        else:
            en, es = pair["en"], pair["es"]
            target = lambda m: next(x["token"] for x in m["evidence"] if x["target"] == m["depth"])
            anchors = {x["ref"]: x["token"] for x in en["evidence"]}
            cells_out[(family, window, depth)].append(dict(
                target_shift=target(es) - target(en),
                anchor_shift_max=max((abs(x["token"] - anchors[x["ref"]]) for x in es["evidence"] if x["ref"] in anchors),
                                     default=None),
                prompt_delta=es["prompt_n"] - en["prompt_n"], same_expected=es["expected"] == en["expected"],
                within=pair_parity(en, es, limits)["within"],
                same_sources=[s for s, _ in es["sources"]] == [s for s, _ in en["sources"]],
                filler_delta=sum(n for _, n in es["sources"]) - sum(n for _, n in en["sources"])))
    rows = []
    for (family, window, depth), items in sorted(cells_out.items()):
        shifts = [abs(i["target_shift"]) for i in items]
        rows.append(dict(family=family, window=window, depth=depth, pairs=len(items),
                         target_shift_mean=sum(i["target_shift"] for i in items) / len(items),
                         target_shift_abs_max=max(shifts), target_shift_abs_max_pp=round(100 * max(shifts) / window, 3),
                         anchor_shift_abs_max=max(i["anchor_shift_max"] or 0 for i in items),
                         prompt_delta_min=min(i["prompt_delta"] for i in items),
                         prompt_delta_max=max(i["prompt_delta"] for i in items),
                         filler_delta_min=min(i["filler_delta"] for i in items),
                         filler_delta_max=max(i["filler_delta"] for i in items),
                         oracle_mismatches=sum(not i["same_expected"] for i in items),
                         outside_limits=sum(not i["within"] for i in items),
                         source_mismatches=sum(not i["same_sources"] for i in items)))
    return dict(cells=rows, pairs=sum(r["pairs"] for r in rows), orphans=orphans, limits=limits,
                outside_limits=sum(r["outside_limits"] for r in rows),
                oracle_mismatches=sum(r["oracle_mismatches"] for r in rows),
                source_mismatches=sum(r["source_mismatches"] for r in rows),
                target_shift_abs_max_pp=max((r["target_shift_abs_max_pp"] for r in rows), default=None),
                prompt_delta_abs_max=max((max(-r["prompt_delta_min"], r["prompt_delta_max"]) for r in rows), default=None))


# --- outcome categories ------------------------------------------------------------------------------

RECORD = re.compile(r"registry / (\S+) / (\w+) / key=(V\d+)")
MULTI = re.compile(r"/ (release|debug) / (K\d+)=(V\d+)")
SELECTED = re.compile(r"selected cluster=(V\d+) / reserved=(\d+)")
INVENTORY = re.compile(r"inventory / cluster=(V\d+) / total=(\d+)")
CATEGORIES = ("exact", "format", "value_format", "false_abstention", "calculation", "distractor",
              "false_positive", "fabricated", "wrong_keys", "unparseable", "truncated", "invalid",
              "cache_mismatch", "group_invalid", "alias_convention", "unsent")
# Neither a pass nor a failure: left out of every rate and pair, and counted apart.
# A cold wave without cold-cache evidence measured something else (cache_mismatch).
NOT_SCORED = ("unsent", "alias_convention", "cache_mismatch")


def alias_defined(case):
    """Whether the system instructions state that `live` means production."""
    return ALIAS_DEFINITION[case.lang] in scenario(case, {})[0]


def _records(case):
    prefix, records, _, _, _ = scenario(case, {})
    return prefix.split("\n", 1)[0], records


def roles(case):
    """Map every value in the rendered records to the role of its record."""
    ticket, records = _records(case)
    out = {}
    for _, _, block in records:
        for ident, env, value in RECORD.findall(block):
            if ident == ticket and env in ("production", "live"):
                kind = "target"
            else:
                kind = ("staging" if env == "staging" else "lexical" if env == "products"
                        else "archive" if ident.endswith("-archive") else "B" if ident.endswith("-B") else "other")
                kind += "" if ident.startswith(ticket) else "_renamed"
            out[value] = kind
        for kind, key, value in MULTI.findall(block):
            out[value] = f"{kind}:{key}"
        for value, _ in SELECTED.findall(block):
            out[value] = "target"
        for value, _ in INVENTORY.findall(block):
            out.setdefault(value, "inventory_other")
    return out


def field_positions(case):
    """Requested position of the record that holds each expected field (multi and join)."""
    _, records = _records(case)
    out = {}
    for pos, _, block in records:
        for kind, key, _ in MULTI.findall(block):
            if kind == "release":
                out[key] = pos
        if SELECTED.search(block):
            out["cluster"] = pos
    return out


def _join_numbers(case):
    _, records = _records(case)
    text = "".join(b for _, _, b in records)
    (cluster, reserved), = SELECTED.findall(text)
    totals = dict(INVENTORY.findall(text))
    other = next(v for k, v in totals.items() if k != cluster)
    return int(reserved), int(totals[cluster]), int(other)


def _loose(value):
    value = re.sub(r"\s+", "", value).upper()
    return value[1:] if re.fullmatch(r"V\d+", value) else value


def _calculation(value, case):
    """Label a wrong but numeric `free` value of a join."""
    if not re.fullmatch(r"-?\d+", value.strip()):
        return None
    got = int(value)
    reserved, total, other = _join_numbers(case)
    return "calculation:" + {total: "total_only", reserved: "reserved_only", other - reserved: "other_cluster",
                             total + reserved: "added", reserved - total: "reversed"}.get(got, "arithmetic")


def _parse(text):
    def unique(items):
        if len(dict(items)) != len(items):
            raise ValueError("duplicate key")
        return dict(items)

    for fenced in (False, True):
        candidate = text
        if fenced:
            fence = chr(96) * 3
            body = text.strip()
            if not (body.startswith(fence) and body.endswith(fence) and len(body) >= 6):
                return None, False
            candidate = body[3:-3].removeprefix("json").strip()
        try:
            answer = json.loads(candidate, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            continue
        return (answer, fenced) if isinstance(answer, dict) else (None, fenced)
    return None, False


def classify(family, seed, depth, lang, split, expected, row):
    """One category per request plus field labels and positions.

    Format errors (`format`: fence or non-string scalar, `value_format`: right value
    with a dropped `V` prefix, other letter case or spaces) stay apart from content errors.
    """
    if row is None or not row.get("submitted", row["status"] in TERMINAL):
        return dict(category="unsent", fields={}, positions={})
    if row["status"] == "truncated" or row.get("truncated"):
        return dict(category="truncated", fields={}, positions={})
    if row["status"] != "ok":
        return dict(category="invalid", fields={}, positions={})
    if not row.get("cache_expected", True):
        return dict(category="cache_mismatch", fields={}, positions={})
    answer, fenced = _parse(row["text"])
    if answer is None:
        return dict(category="unparseable", fields={}, positions={})
    if set(answer) != set(expected):
        return dict(category="wrong_keys", fields={}, positions={})
    case = Case(family, seed, depth, lang, split=split)
    known = {_loose(v): role for v, role in roles(case).items()}
    # The target record says `live` and nothing defines it: a non-answer (UNKNOWN, N/A,
    # empty, null...) follows a naming convention, not a retrieval error. Kept apart
    # from every rate and from the false_abstention field label.
    undefined_alias = any(f"registry / {_records(case)[0]} / live /" in b for _, _, b in _records(case)[1]) \
        and not alias_defined(case)
    labels = {}
    for key, want in expected.items():
        got = answer[key]
        value = got if isinstance(got, str) else str(got)
        loose = _loose(value)
        if undefined_alias and loose in NON_ANSWERS:
            labels[key] = "alias_convention"
        elif value == want:
            labels[key] = "exact"
        elif loose == _loose(want):
            labels[key] = "value_format"
        elif want == "UNKNOWN":
            labels[key] = "false_positive:" + known[loose] if loose in known else "fabricated"
        elif loose == "UNKNOWN":
            labels[key] = "false_abstention"
        elif key == "free" and base(family) == "join" and _calculation(value, case):
            labels[key] = _calculation(value, case)
        elif loose in known:
            labels[key] = "distractor:" + known[loose]
        else:
            labels[key] = "fabricated"
    kinds = {v.split(":")[0] for v in labels.values()}
    positions = field_positions(case)
    if undefined_alias and kinds == {"alias_convention"}:
        return dict(category="alias_convention", fields=labels, positions=positions)
    for category in ("fabricated", "false_positive", "distractor", "calculation", "false_abstention", "value_format"):
        if category in kinds:
            return dict(category=category, fields=labels, positions=positions)
    plain = all(isinstance(v, str) for v in answer.values())
    return dict(category="exact" if not fenced and plain else "format", fields=labels, positions=positions)


# --- statistics --------------------------------------------------------------------------------------

def binomial_less(k, n, p0):
    """One-sided exact p-value of observing at most K successes in N under P0."""
    return sum(math.comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(k + 1)) if n else None


def fisher(a_pass, a_n, b_pass, b_n):
    """Two-sided Fisher exact test on a 2×2 table."""
    if not a_n or not b_n:
        return None
    total, passes = a_n + b_n, a_pass + b_pass

    def prob(x):
        return math.comb(a_n, x) * math.comb(b_n, passes - x) / math.comb(total, passes)

    observed = prob(a_pass)
    lo, hi = max(0, passes - b_n), min(a_n, passes)
    return min(1.0, sum(p for p in map(prob, range(lo, hi + 1)) if p <= observed * (1 + 1e-7)))


def _rate(n, k):
    bounds = wilson(k, n)
    return dict(n=n, passed=k, rate=k / n if n else None, wilson95=list(bounds) if bounds else None)


def newcombe_unpaired(a, b):
    """Hybrid score interval for the unpaired difference b − a."""
    if not a["n"] or not b["n"]:
        return None
    (la, ua), (lb, ub) = a["wilson95"], b["wilson95"]
    pa, pb = a["rate"], b["rate"]
    d = pb - pa
    return [d - math.sqrt((pb - lb) ** 2 + (ua - pa) ** 2), d + math.sqrt((ub - pb) ** 2 + (pa - la) ** 2)]


def newcombe_paired(both, only_a, only_b, neither):
    """Newcombe's method 10 interval for the paired difference rate_b − rate_a."""
    n = both + only_a + only_b + neither
    if not n:
        return None
    pa, pb = (both + only_a) / n, (both + only_b) / n
    (la, ua), (lb, ub) = wilson(both + only_a, n), wilson(both + only_b, n)
    num = both * neither - only_a * only_b
    den = math.sqrt((both + only_a) * (only_b + neither) * (both + only_b) * (only_a + neither))
    phi = 0.0 if not den else (max(num - n / 2, 0) if num > 0 else num) / den
    d = pb - pa
    lower = math.sqrt(max(0.0, (pb - lb) ** 2 - 2 * phi * (pb - lb) * (ua - pa) + (ua - pa) ** 2))
    upper = math.sqrt(max(0.0, (ub - pb) ** 2 - 2 * phi * (ub - pb) * (pa - la) + (pa - la) ** 2))
    return [max(-1.0, d - lower), min(1.0, d + upper)]


def holm(values):
    """Holm adjustment. A missing p-value counts as 1.0, so it keeps the family size."""
    order = sorted((1.0 if p is None else p, i) for i, p in enumerate(values))
    out, running = [None] * len(values), 0.0
    for rank, (p, i) in enumerate(order):
        running = max(running, min(1.0, (len(order) - rank) * p))
        out[i] = None if values[i] is None else running
    return out


def benjamini_hochberg(values):
    """Benjamini–Hochberg adjustment. A missing p-value counts as 1.0 in the family."""
    order = sorted((1.0 if p is None else p, i) for i, p in enumerate(values))
    out, running = [None] * len(values), 1.0
    for rank in range(len(order) - 1, -1, -1):
        p, i = order[rank]
        running = min(running, len(order) * p / (rank + 1))
        out[i] = None if values[i] is None else min(1.0, running)
    return out


# --- collection --------------------------------------------------------------------------------------

def _rows(directory):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))

    def read(name):
        with (directory / (name + ".jsonl")).open(encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    return manifest, {g["id"]: g for g in read("groups")}, {c["group"]: c for c in read("cases")}, \
        {r["group"]: r for r in read("requests")}


def check_run(directory, manifest, expected, agreed):
    """Reject a run whose identity differs from the freeze record or from earlier runs."""
    name = Path(directory).name
    for key in ("version", "corpus_sha256", "modules"):
        if canonical(manifest.get(key)) != canonical(expected[key]):
            raise ValueError(f"run {name}: mismatched {key}")
    for section in ("request", "health", "engine", "sensors"):
        recorded = manifest.get(section) or {}
        for key, value in expected[section].items():
            if value is not None and recorded.get(key) != value:
                raise ValueError(f"run {name}: mismatched {section}.{key}")
    path = Path(directory) / INSTANCE_FILE
    if not path.is_file():
        raise ValueError(f"run {name}: missing {INSTANCE_FILE}")
    instance = json.loads(path.read_text(encoding="utf-8"))
    for key, value in expected["instance"].items():
        got = instance.get(key)
        if value is None and not (isinstance(got, str) and got.strip()):
            raise ValueError(f"run {name}: {INSTANCE_FILE} lacks {key}")
        if value is not None and got != value:
            raise ValueError(f"run {name}: mismatched instance.{key}")
    shared = {key: manifest.get(key) for key in expected["agree"]}
    shared["instance"] = {k: instance.get(k) for k in expected["instance"]}
    if agreed and canonical(agreed[0]) != canonical(shared):
        raise ValueError(f"run {name}: differs from the first run in {', '.join(sorted(k for k in shared if canonical(shared[k]) != canonical(agreed[0][k])))}")
    agreed.append(shared)


def collect(plan, runs, expected=None):
    """Join frozen waves with the first submitted attempt across ordered run directories."""
    waves = {vars(w)["id"]: vars(w) for w in read_plan(plan)}
    seen, repeats, agreed = {}, Counter(), []
    for directory in runs:
        manifest, groups, cases, requests = _rows(directory)
        if manifest.get("version") != VERSION:
            raise ValueError("wrong protocol")
        if expected is not None:
            check_run(directory, manifest, expected, agreed)
        for spec in manifest["plan"]:
            if canonical(waves.get(spec["id"])) != canonical(spec):
                raise ValueError(f"wave {spec['id']} is not in the frozen plan")
            row = requests.get(spec["id"])
            earlier = seen.get(spec["id"])
            if earlier and earlier["request"] is not None and earlier["request"].get("submitted", True):
                repeats[spec["id"]] += row is not None
                continue
            seen[spec["id"]] = dict(group=groups.get(spec["id"]), case=cases.get(spec["id"]), request=row)
    return waves, seen, repeats


def cache_evidence(wave, attempt, check=CACHE_CHECK):
    """Per-request proof that a cold wave was prefilled from scratch. Spacing is no proof.

    Returns the reasons a submitted request fails the gate, an empty list when it
    passes, or None when there is nothing to check (unsent, or not a cold wave).
    """
    row, meta = (attempt or {}).get("request"), (attempt or {}).get("case") or {}
    if wave.get("cache", "cold") != "cold" or not row or not row.get("submitted", row.get("status") in TERMINAL):
        return None
    timings, usage = row.get("timings") or {}, row.get("usage") or {}
    reasons = []
    if timings.get("cache_n") != check["cache_n"]:
        reasons.append("cache_n")
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached is not None and cached != check["cached_tokens"]:
        reasons.append("cached_tokens")
    rendered = meta.get("prompt_n")
    if check["prompt_n_equals_rendered"] and not (rendered and timings.get("prompt_n") == rendered
                                                   and usage.get("prompt_tokens") in (None, rendered)):
        reasons.append("prompt_n")
    ceiling = check["max_prefill_tokens_per_s"]
    rate = timings.get("prompt_per_second")
    if not isinstance(rate, (int, float)) or rate > ceiling:
        reasons.append("prefill_rate")
    first, start = row.get("first_ns"), row.get("start_ns")
    if not (rendered and first and start and first > start and rendered / ((first - start) / 1e9) <= ceiling):
        reasons.append("ttft")
    return reasons


def group_status(attempt):
    """The collector's status of the wave's group, or "missing" when none was written."""
    group = (attempt or {}).get("group")
    return group.get("status", "missing") if isinstance(group, dict) else "missing"


def cache_gate(plan, runs, check=CACHE_CHECK, block=None):
    """The cache check of a closed pilot or block: every planned cold wave must be
    submitted and pass. A missing or unsubmitted cold wave is a failure. Probes are
    only reported."""
    waves, attempts, _ = collect(plan, runs)
    cold, failures, probes, planned = 0, [], [], 0
    for wid, w in waves.items():
        if block is not None and w["block"] != block:
            continue
        if w.get("cache", "cold") != "cold":
            row = (attempts.get(wid) or {}).get("request") or {}
            probes.append(dict(id=wid, block=w["block"], cache_n=(row.get("timings") or {}).get("cache_n"),
                               prompt_per_second=(row.get("timings") or {}).get("prompt_per_second")))
            continue
        planned += 1
        reasons = cache_evidence(w, attempts.get(wid), check)
        if reasons is None:
            failures.append(dict(id=wid, reasons=["unsent"]))
            continue
        cold += 1
        status = group_status(attempts.get(wid))
        if status != "complete":
            reasons = reasons + [f"group:{status}"]
        if reasons:
            failures.append(dict(id=wid, reasons=reasons))
    return dict(cold_planned=planned, cold_checked=cold, failures=failures, probes=probes, thresholds=check,
                block=block, passed=bool(planned) and cold == planned and len(failures) <= check["pilot_max_failures"],
                on_failure=check["on_failure"])


def _reuse(wave):
    return wave["block"] in (CACHE_REUSE_BLOCK, "cache-probe") or wave.get("cache", "cold") != "cold"


def _outcome(wave, attempt, check=CACHE_CHECK):
    expected = scenario(Case(wave["family"], wave["seed"], wave["depth"], wave["lang"], split=wave["split"]), {})[-1]
    case = (attempt or {}).get("case")
    if case and case["expected"] != expected:
        raise ValueError(f"recorded answer key differs for {wave['id']}")
    result = classify(wave["family"], wave["seed"], wave["depth"], wave["lang"], wave["split"], expected,
                      (attempt or {}).get("request"))
    reasons = cache_evidence(wave, attempt, check)
    if reasons and result["category"] not in ("unsent", "truncated", "invalid"):
        result = dict(category="cache_mismatch", fields={}, positions={}, cache_reasons=reasons)
    status = group_status(attempt)
    if status != "complete" and result["category"] not in ("unsent", "cache_mismatch"):
        # Submitted, but its group was not closed cleanly: a failed attempt, kept in
        # the denominator. The answer's own category is kept for inspection.
        result = dict(category="group_invalid", fields={}, positions={}, group_status=status,
                      answer_category=result["category"])
    score = ((attempt or {}).get("request") or {}).get("score", {})
    category = result["category"]
    result.update(strict=category == "exact", content=category in ("exact", "format"),
                  lenient=category in ("exact", "format", "value_format"),
                  f1=score.get("f1") if category not in NOT_SCORED else None, meta=case)
    return result


def _metric(outcome, metric):
    if metric.startswith("field:"):
        return outcome["fields"].get(metric[6:]) == "exact"
    return outcome[metric]


def summarize_cell(items):
    counts = Counter(o["category"] for o in items)
    fields = Counter(label for o in items for label in o["fields"].values())
    by_position = defaultdict(lambda: [0, 0])
    for o in items:
        for key, pos in o.get("positions", {}).items():
            if key in o["fields"]:
                by_position[pos][0] += o["fields"][key] == "exact"
                by_position[pos][1] += 1
    submitted = [o for o in items if o["category"] not in NOT_SCORED]
    f1 = [o["f1"] for o in submitted if o["f1"] is not None]
    sent = len(items) - counts["unsent"]
    mismatch = counts["cache_mismatch"] / sent if sent else None
    group_invalid = counts["group_invalid"] / sent if sent else None
    return dict(planned=len(items), unsent=counts["unsent"], sent=sent, alias_convention=counts["alias_convention"],
                submitted=len(submitted),
                denominator="submitted = sent − alias_convention − cache_mismatch; every rate uses it",
                cache_mismatch_fraction=mismatch,
                cache_flag=mismatch is not None and mismatch > CELL_CACHE_MISMATCH_FRACTION,
                group_invalid=counts["group_invalid"], group_invalid_fraction=group_invalid,
                group_flag=group_invalid is not None and group_invalid > CELL_GROUP_INVALID_FRACTION,
                categories=dict(sorted(counts.items())), field_labels=dict(sorted(fields.items())),
                field_exact_by_position={str(p): dict(exact=v[0], fields=v[1]) for p, v in sorted(by_position.items())},
                exact=_rate(len(submitted), sum(o["strict"] for o in submitted)),
                content=_rate(len(submitted), sum(o["content"] for o in submitted)),
                lenient=_rate(len(submitted), sum(o["lenient"] for o in submitted)),
                format_only=counts["format"], value_format=counts["value_format"],
                false_positive=counts["false_positive"], fabricated=counts["fabricated"],
                calculation=counts["calculation"], truncated=counts["truncated"],
                invalid=counts["invalid"], cache_mismatch=counts["cache_mismatch"], mean_f1=sum(f1) / len(f1) if f1 else None)


def _paired(spec, waves, outcomes, metric, limits, use_parity):
    table, missing, excluded, not_scored, group_a, group_b = Counter(), 0, 0, 0, 0, 0
    for i, j in pairs(spec, list(waves.values())):
        x, y = outcomes[i], outcomes[j]
        if "unsent" in (x["category"], y["category"]):
            missing += 1
            continue
        if {x["category"], y["category"]} & set(NOT_SCORED):
            not_scored += 1
            continue
        if use_parity and x["meta"] and y["meta"] and not pair_parity(x["meta"], y["meta"], limits)["within"]:
            excluded += 1
            continue
        table[_metric(x, metric), _metric(y, metric)] += 1
        group_a += x["category"] == "group_invalid"
        group_b += y["category"] == "group_invalid"
    n = sum(table.values())
    both, only_a, only_b, neither = table[True, True], table[True, False], table[False, True], table[False, False]
    return dict(pairs=n, missing=missing, excluded_parity=excluded, not_scored=not_scored,
                group_invalid_a=group_a, group_invalid_b=group_b, both_pass=both, only_a=only_a, only_b=only_b,
                both_fail=neither, a=_rate(n, both + only_a), b=_rate(n, both + only_b),
                difference=(only_b - only_a) / n if n else None,
                difference_ci95=newcombe_paired(both, only_a, only_b, neither),
                p=mcnemar(only_a, only_b) if n else None)


def _contrast(spec, waves, outcomes, limits):
    out = dict(spec)
    touched = [o for i, o in outcomes.items()
               if any(_select(waves[i], side) for side in ((spec["a"], spec["b"]) if spec.get("b") else (spec["a"],)))
               and o["category"] != "unsent"]
    out["cache_mismatch_fraction"] = (sum(o["category"] == "cache_mismatch" for o in touched) / len(touched)
                                      if touched else None)
    out["cache_flag"] = bool(touched) and out["cache_mismatch_fraction"] > CELL_CACHE_MISMATCH_FRACTION
    # Group-invalid attempts count as failures; report them per arm so that an
    # imbalance between the arms is visible rather than silent.
    arms = {}
    for name in ("a", "b"):
        if spec.get(name):
            sent = [o for i, o in outcomes.items() if _select(waves[i], spec[name]) and o["category"] != "unsent"]
            bad = sum(o["category"] == "group_invalid" for o in sent)
            arms[name] = dict(sent=len(sent), group_invalid=bad, fraction=bad / len(sent) if sent else None)
    out["group_invalid"] = arms
    out["group_flag"] = any(a["fraction"] is not None and a["fraction"] > CELL_GROUP_INVALID_FRACTION
                            for a in arms.values())
    metrics = [spec["metric"]] + [m for m in ("strict", "content", "lenient") if m != spec["metric"]]

    def side(selector):
        return [o for i, o in outcomes.items() if _select(waves[i], selector) and o["category"] not in NOT_SCORED]

    for metric in metrics:
        if spec["kind"] == "binomial":
            items = side(spec["a"])
            rate = _rate(len(items), sum(_metric(o, metric) for o in items))
            out[metric] = dict(a=rate, p=binomial_less(rate["passed"], rate["n"], spec["p0"]))
        elif spec["kind"] == "unpaired":
            ra, rb = side(spec["a"]), side(spec["b"])
            sa, sb = _rate(len(ra), sum(_metric(o, metric) for o in ra)), _rate(len(rb), sum(_metric(o, metric) for o in rb))
            out[metric] = dict(a=sa, b=sb, difference_ci95=newcombe_unpaired(sa, sb),
                               p=fisher(sa["passed"], sa["n"], sb["passed"], sb["n"]))
        else:
            main = _paired(spec, waves, outcomes, metric, limits, True)
            main["sensitivity_all_pairs"] = _paired(spec, waves, outcomes, metric, limits, False)
            total = main["pairs"] + main["excluded_parity"]
            main["parity_flag"] = bool(total and main["excluded_parity"] > limits["flag_excluded_fraction"] * total)
            out[metric] = main
    return out


def analyze(plan, runs, contrast_list=None, freeze=None):
    """Grade closed runs. With a freeze record, check run identity and use its contrasts and limits."""
    record = json.loads(Path(freeze).read_text(encoding="utf-8")) if freeze else None
    if record and sha(Path(plan).read_bytes()) not in {p["sha256"] for p in record["plans"].values()}:
        raise ValueError("plan is not part of this freeze record")
    limits = record["parity"] if record else PARITY
    check = record.get("cache_check", CACHE_CHECK) if record else CACHE_CHECK
    waves, attempts, repeats = collect(plan, runs, record["expected_run"] if record else None)
    # Cache-reuse probes are reported on their own and never enter a quality cell or contrast.
    reuse = {wid: w for wid, w in waves.items() if _reuse(w)}
    waves = {wid: w for wid, w in waves.items() if wid not in reuse}
    outcomes = {wid: _outcome(w, attempts.get(wid), check) for wid, w in waves.items()}
    cells_out, pooled = defaultdict(list), defaultdict(list)
    for wid, w in waves.items():
        cells_out[(w["block"], w["split"], w["lang"], w["family"], w["window"], w["depth"])].append(outcomes[wid])
        # Depths are distinct instances. Windows and languages repeat an instance and are never pooled.
        pooled[(w["block"], w["split"], w["lang"], w["family"], w["window"])].append(outcomes[wid])
    specs = contrast_list if contrast_list is not None else (record["contrasts"] if record else contrasts())
    present = [s for s in specs if any(_select(w, s["a"]) for w in waves.values())]
    results = [_contrast(s, waves, outcomes, limits) for s in present]
    # Each tier is its own family. Exploratory (ES/EN) results never enter the other two.
    for tier, adjust in (("primary", holm), ("secondary", benjamini_hochberg), ("exploratory", benjamini_hochberg)):
        chosen = [r for r in results if r.get("tier", "secondary") == tier]
        for r, p in zip(chosen, adjust([r[r["metric"]]["p"] for r in chosen])):
            r["p_adjusted"] = p
            r["adjustment"] = "holm" if tier == "primary" else "benjamini-hochberg"
    groups = defaultdict(list)
    for r in results:
        if r.get("group") and r["kind"] == "paired" and r["group"] not in NO_HETEROGENEITY:
            m = r[r["metric"]]
            groups[r["group"]].append(dict(name=r["name"], reading=r.get("reading"), pairs=m["pairs"],
                                           difference=m["difference"], difference_ci95=m["difference_ci95"]))
    heterogeneity = {}
    for name, members in sorted(groups.items()):
        cis = [m["difference_ci95"] for m in members if m["difference_ci95"]]
        heterogeneity[name] = dict(members=members, intervals_overlap=bool(cis) and max(c[0] for c in cis)
                                   <= min(c[1] for c in cis))
    metas = [o["meta"] for o in outcomes.values() if o["meta"]]
    return dict(protocol=record["protocol"] if record else None, analysis_version=ANALYSIS_VERSION,
                analysis_sha256=sha(Path(__file__).read_bytes()), runs=[Path(r).name for r in runs],
                repeats_ignored=dict(repeats),
                cells=[dict(block=k[0], split=k[1], lang=k[2], family=k[3], window=k[4], depth=k[5], **summarize_cell(v))
                       for k, v in sorted(cells_out.items())],
                pooled_over_depth=[dict(block=k[0], split=k[1], lang=k[2], family=k[3], window=k[4], **summarize_cell(v))
                                   for k, v in sorted(pooled.items())],
                contrasts=results, heterogeneity=heterogeneity,
                parity={k: v for k, v in parity(metas, limits).items() if k != "details"},
                cache=dict(cold_failures=sorted((wid, o["cache_reasons"]) for wid, o in outcomes.items()
                                                if o.get("cache_reasons")),
                           cell_limit=CELL_CACHE_MISMATCH_FRACTION,
                           group_cell_limit=CELL_GROUP_INVALID_FRACTION,
                           group_flagged_cells=[dict(block=k[0], lang=k[2], family=k[3], window=k[4], depth=k[5])
                                                for k, v in sorted(cells_out.items()) if summarize_cell(v)["group_flag"]],
                           flagged_cells=[dict(block=k[0], lang=k[2], family=k[3], window=k[4], depth=k[5])
                                          for k, v in sorted(cells_out.items()) if summarize_cell(v)["cache_flag"]],
                           reuse_probes=[dict(id=wid, block=w["block"], cache=w.get("cache"),
                                              cache_n=(((attempts.get(wid) or {}).get("request") or {})
                                                       .get("timings") or {}).get("cache_n"))
                                         for wid, w in reuse.items()]),
                statistical_claim=(record.get("statistical_claim") if record else None) or NO_FREEZE_CLAIM)


def tail(plan, runs, block=None):
    """Frozen waves without a submitted attempt, in their original order."""
    waves, attempts, _ = collect(plan, runs)
    done = {wid for wid, a in attempts.items() if a["request"] is not None and a["request"].get("submitted", True)}
    return [w for wid, w in waves.items() if wid not in done and block in (None, w["block"])]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    rend = sub.add_parser("render", help="render a plan with a byte tokenizer and compare matched variants")
    rend.add_argument("--corpus", type=Path, required=True)
    rend.add_argument("--plan", type=Path, required=True)
    rend.add_argument("--window", type=int, action="append")
    drift = sub.add_parser("drift", help="render an ES/EN plan with a byte tokenizer and compare the twins")
    drift.add_argument("--corpus", type=Path, required=True)
    drift.add_argument("--plan", type=Path, required=True)
    for cmd in (rend, drift):
        cmd.add_argument("--url", help="dedicated instance whose exact tokenizer to use (no generation)")
        cmd.add_argument("--model", help="model name for --url")
        cmd.add_argument("--deny-url", action="append", default=[])
    gate = sub.add_parser("cache-gate", help="check the cold-cache evidence of closed pilot runs")
    gate.add_argument("--plan", type=Path, required=True)
    gate.add_argument("runs", type=Path, nargs="+")
    gate.add_argument("--block", help="check one closed block, e.g. core, before starting the next")
    for name, text in (("tail", "write unsent waves of a frozen plan to a new file"),
                       ("analyze", "grade closed runs against a frozen plan")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--plan", type=Path, required=True)
        cmd.add_argument("runs", type=Path, nargs="*")
        cmd.add_argument("--out", type=Path, required=name == "tail")
        if name == "tail":
            cmd.add_argument("--block", help="keep only one block, e.g. core")
        else:
            cmd.add_argument("--freeze", type=Path, help="freeze record: check run identity, use its contrasts")
    args = parser.parse_args(argv)
    if args.cmd in ("render", "drift"):
        if args.url and not args.model:
            parser.error("--url needs --model")
        try:
            codec = server_codec(args.url, args.model, args.deny_url) if args.url else None
        except ValueError as exc:
            parser.error(str(exc))
        if args.cmd == "render":
            print(canonical(render(Corpus(args.corpus), args.plan, codec, windows=args.window)))
        else:
            result = language_drift(_metas(Corpus(args.corpus), args.plan, codec))
            print(canonical(result))
            if result["orphans"] or result["oracle_mismatches"] or result["outside_limits"]:
                parser.exit(1, "ES/EN gate failed: orphan twins, oracle mismatches or pairs outside the limits\n")
    elif args.cmd == "cache-gate":
        result = cache_gate(args.plan, args.runs, block=args.block)
        print(canonical(result))
        if not result["passed"]:
            parser.exit(1, "cache gate failed: stop before the evaluation\n")
    elif args.cmd == "tail":
        rest = tail(args.plan, args.runs, args.block)
        if not rest:
            parser.exit(0, "no unsent waves\n")
        with args.out.open("xb") as f:
            f.write(_plan_bytes(rest))
        # Pass this digest to `longserve run --approved-plan` for the resumed run.
        print(canonical(dict(waves=len(rest), sha256=sha(args.out.read_bytes()))))
    else:
        result = canonical(analyze(args.plan, args.runs, freeze=args.freeze))
        if args.out:
            with args.out.open("x", encoding="utf-8") as f:
                f.write(result + "\n")
        else:
            print(result)


if __name__ == "__main__":
    main()
