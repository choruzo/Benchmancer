"""LS-02 retrieval diagnostics: a frozen plan and an offline matched analysis.

Nothing here contacts a server. `plan` regenerates the versioned pilot and
evaluation plans, `check` compares them with the frozen record, `render` checks
matched variants with a byte tokenizer, `tail` lists unsent waves after an
interruption and `analyze` grades closed LongServe runs by outcome category.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from .configs import mcnemar, wilson
from .longcases import (CORPUS_SHA256, DEPTHS, VARIANTS, VERSION, Case, Corpus, Renderer, canonical,
                        scenario, sha)
from .longserve import read_plan

PROTOCOL = "ls02-diagnostics-1"
ORDER_SEED = 31_2027_0101
SPACING = 12          # minimum waves between two waves that share source order and values
SEEDS_PER_CELL = 10
RESERVE = 512
LOOKUPS = ("lookup", "lookup_distinct", "lookup_nostaging", "lookup_mirror")
ABSENTS = ("absent", "absent_distinct", "absent_nostaging", "absent_unrelated", "absent_mirror")
MULTIS = ("multi2", "multi4", "multi8")
LENGTH = ("lookup", "lookup_nostaging", "absent", "absent_unrelated")
K = 1024
# Medians from the exploratory sweep (#30). 16K and 64K use the measured prefill rate.
TTFT_S = {8192: 1.8, 32768: 7.4, 131072: 31.1}
PREFILL_TPS, DECODE_TPS, PADDING_S, OVERHEAD_S = 4300, 200, 5.0, 2.0
OUTPUT_TOKENS = {"multi2": 30, "multi4": 56, "multi8": 110}
DISK_PER_WAVE_KB, CORPUS_MB = 37.6, 12.5   # 4.7 MB per 125 waves in the sweep


def base(family):
    for suffix in VARIANTS:
        if family.endswith(suffix):
            return family.removesuffix(suffix)
    return family


def cells():
    """Preregistered cells. Mirror variants exist only where they flip the competitor's side."""
    out, seen = [], set()

    def add(tier, families, windows, depths):
        for family in families:
            for window in windows:
                for depth in depths:
                    if family.endswith("_mirror") and depth not in (25, 50, 75):
                        continue
                    if (family, window, depth) not in seen:
                        seen.add((family, window, depth))
                        out.append(dict(tier=tier, family=family, window=window, depth=depth))

    add("primary", LOOKUPS + ABSENTS, (32 * K,), DEPTHS)
    add("primary", MULTIS, (32 * K,), (50, 75, 95))
    add("primary", LENGTH, (8 * K, 16 * K, 64 * K, 128 * K), (75,))
    add("extension", LOOKUPS + ABSENTS, (128 * K,), (50, 75, 95))
    add("extension", ("lookup", "absent"), (128 * K,), (5, 25))
    add("extension", MULTIS, (128 * K,), (75,))
    add("extension", LENGTH, (8 * K, 16 * K, 64 * K), (95,))
    add("extension", ("lookup",), (8 * K, 16 * K, 64 * K), (50,))
    return out


def seeds(name, n):
    """Distinct seven-digit seeds. The exploratory sweep used small seeds such as 201 and 301."""
    return sorted(random.Random(f"{PROTOCOL}/{name}").sample(range(1_000_000, 10_000_000), n))


def _wave(prefix, i, split, block, family, window, depth, seed, cache="cold"):
    return dict(id=f"{prefix}{i:04d}-{family}-{window // K}k-d{depth}-s{seed}", split=split, block=block,
                family=family, window=window, depth=depth, seed=seed, lang="en", sessions=1,
                cache=cache, reserve=RESERVE)


def _salt(w):
    return Case(w["family"], w["seed"], w["depth"], w["lang"], split=w["split"]).salt


def _spaced(waves, rng, gap, last):
    """Shuffle while keeping waves that share a source order at least GAP apart."""
    for _ in range(200):
        pool, out, seen = waves[:], [], dict(last)
        rng.shuffle(pool)
        while pool:
            i = next((i for i, w in enumerate(pool)
                      if len(out) + seen["_n"] - seen.get(_salt(w), -gap - 1) > gap), None)
            if i is None:
                break
            w = pool.pop(i)
            seen[_salt(w)] = len(out) + seen["_n"]
            out.append(w)
        else:
            seen["_n"] += len(out)
            last.clear()
            last.update(seen)
            return out
    raise ValueError("could not satisfy the spacing constraint")


def evaluation_plan():
    rng = random.Random(ORDER_SEED)
    chosen = seeds("eval", SEEDS_PER_CELL)
    order, last = [], {"_n": 0}
    for tier in ("primary", "extension"):
        rows = [(c, s) for c in cells() if c["tier"] == tier for s in chosen]
        rows = [dict(family=c["family"], window=c["window"], depth=c["depth"], seed=s, split="eval",
                     lang="en", block=tier) for c, s in rows]
        order += _spaced(rows, rng, SPACING, last)
    return [_wave("e", i + 1, "eval", w["block"], w["family"], w["window"], w["depth"], w["seed"])
            for i, w in enumerate(order)]


def pilot_plan():
    """Fixed order, smallest windows first. Disjoint background files and seeds."""
    seed = seeds("pilot", 1)[0]
    waves = []
    for window in (8 * K, 32 * K, 128 * K):
        for family in LOOKUPS + ABSENTS + MULTIS:
            waves.append(("pilot", family, window, 75, "cold"))
            if window == 32 * K and family == "lookup":
                # Cache probes: an immediate repeat and a matched sibling, observed only.
                waves += [("cache-probe", "lookup", window, 75, "observe"),
                          ("cache-probe", "lookup_nostaging", window, 75, "observe")]
    return [_wave("p", i + 1, "pilot", block, family, window, depth, seed, cache)
            for i, (block, family, window, depth, cache) in enumerate(waves)]


def contrasts():
    """Preregistered comparisons. Paired ones share instance and, if fixed, window and depth."""
    out = []

    def add(name, kind, a, b):
        out.append(dict(name=name, kind=kind, a=a, b=b))

    late = [50, 75, 95]
    for window, tag in ((32 * K, "32k"), (128 * K, "128k")):
        sel = dict(window=window, depth=late)
        add(f"exact_id_competitor/lookup/{tag}", "paired", dict(sel, family="lookup"), dict(sel, family="lookup_nostaging"))
        add(f"near_id_competitor/lookup/{tag}", "paired", dict(sel, family="lookup"), dict(sel, family="lookup_distinct"))
        add(f"exact_id_competitor/absent/{tag}", "paired", dict(sel, family="absent"), dict(sel, family="absent_nostaging"))
        add(f"suffix_near_id/absent/{tag}", "paired", dict(sel, family="absent_nostaging"), dict(sel, family="absent_unrelated"))
        add(f"any_similar_id/absent/{tag}", "paired", dict(sel, family="absent"), dict(sel, family="absent_unrelated"))
        add(f"one_character/absent/{tag}", "paired", dict(sel, family="absent"), dict(sel, family="absent_distinct"))
    early = dict(window=32 * K, depth=[5, 25])
    add("exact_id_competitor/lookup/32k-early", "paired", dict(early, family="lookup"),
        dict(early, family="lookup_nostaging"))
    for window, tag, depths in ((32 * K, "32k", [25, 50, 75]), (128 * K, "128k", [50, 75])):
        for family in ("lookup", "absent"):
            sel = dict(window=window, depth=depths)
            add(f"competitor_side/{family}/{tag}", "paired", dict(sel, family=family),
                dict(sel, family=family + "_mirror"))
    for family in LENGTH:
        for window in (16 * K, 32 * K, 64 * K, 128 * K):
            add(f"length/{family}/d75/8k-vs-{window // K}k", "paired", dict(family=family, window=8 * K, depth=75),
                dict(family=family, window=window, depth=75))
    for family in ("lookup_nostaging", "lookup"):
        add(f"target_depth/{family}/32k", "unpaired", dict(family=family, window=32 * K, depth=[5, 25]),
            dict(family=family, window=32 * K, depth=[75, 95]))
    add("values/multi2-vs-multi8/32k", "unpaired", dict(family="multi2", window=32 * K, depth=late),
        dict(family="multi8", window=32 * K, depth=late))
    return out


def _ttft(window):
    return TTFT_S.get(window, (window - RESERVE) / PREFILL_TPS)


def estimate(waves):
    """Serial duration from the sweep medians, padding and a per-wave allowance."""
    by_window = defaultdict(lambda: dict(waves=0, seconds=0.0))
    for w in waves:
        cost = _ttft(w["window"]) + OUTPUT_TOKENS.get(w["family"], 16) / DECODE_TPS + PADDING_S + OVERHEAD_S
        row = by_window[w["window"]]
        row["waves"] += 1
        row["seconds"] += cost
    total = sum(r["seconds"] for r in by_window.values())
    return dict(requests=sum(w["sessions"] for w in waves), waves=len(waves),
                by_window={str(k): dict(v, seconds=round(v["seconds"])) for k, v in sorted(by_window.items())},
                seconds=round(total), hours=round(total / 3600, 2), pessimistic_hours=round(1.5 * total / 3600, 2),
                run_mb=round(len(waves) * DISK_PER_WAVE_KB / 1024, 1),
                run_mb_upper=round(3 * len(waves) * DISK_PER_WAVE_KB / 1024, 1), corpus_mb=CORPUS_MB,
                assumptions=dict(ttft_s={str(k): v for k, v in TTFT_S.items()}, prefill_tps=PREFILL_TPS,
                                 decode_tps=DECODE_TPS, padding_s=PADDING_S, overhead_s=OVERHEAD_S,
                                 output_tokens=dict(OUTPUT_TOKENS, default=16),
                                 disk_per_wave_kb=DISK_PER_WAVE_KB))


def fingerprint(waves):
    """Digest of every planned case identity, record and answer key. Facts are unused here."""
    rows = []
    for w in waves:
        case = Case(w["family"], w["seed"], w["depth"], w["lang"], split=w["split"])
        rows.append([w["id"], case.key, case.salt, scenario(case, {})])
    return sha(canonical(rows))


def _plan_bytes(waves):
    return ("[\n" + ",\n".join(canonical(w) for w in waves) + "\n]\n").encode()


def freeze_record(files):
    modules = {p.name: sha(p.read_bytes()) for p in sorted(Path(__file__).parent.glob("long*.py"))}
    plans = {}
    for name, (path, waves) in files.items():
        parsed = [vars(w) for w in read_plan(path)]
        plans[name] = dict(file=path.name, sha256=sha(path.read_bytes()), report_plan_sha256=sha(canonical(parsed)),
                           waves=len(waves), requests=sum(w["sessions"] for w in waves),
                           cases_sha256=fingerprint(waves), estimate=estimate(waves),
                           blocks={b: {k: v for k, v in estimate([w for w in waves if w["block"] == b]).items()
                                       if k in ("waves", "hours", "pessimistic_hours")}
                                   for b in sorted({w["block"] for w in waves})})
    chosen = dict(eval=seeds("eval", SEEDS_PER_CELL), pilot=seeds("pilot", 1))
    if set(chosen["eval"]) & set(chosen["pilot"]):
        raise ValueError("pilot and evaluation seeds overlap")
    tiers = Counter(c["tier"] for c in cells())
    return dict(protocol=PROTOCOL, case_version=VERSION, corpus_sha256=CORPUS_SHA256, modules=modules,
                order_seed=ORDER_SEED, spacing=SPACING, seeds_per_cell=SEEDS_PER_CELL, repeats_per_seed=1,
                reserve=RESERVE, seeds=chosen, cells=cells(), cell_counts=dict(tiers), plans=plans,
                contrasts=contrasts())


def write(directory):
    """Create the three frozen files in a new directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    files = {}
    for name, waves in (("pilot", pilot_plan()), ("eval", evaluation_plan())):
        path = directory / f"ls02-{name}.json"
        with path.open("xb") as f:
            f.write(_plan_bytes(waves))
        files[name] = (path, waves)
    record = freeze_record(files)
    with (directory / "ls02-freeze.json").open("x", encoding="utf-8") as f:
        f.write(json.dumps(record, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    return record


def check(directory):
    """Regenerate the plans and compare them byte for byte with a frozen directory."""
    directory = Path(directory)
    problems = []
    frozen = json.loads((directory / "ls02-freeze.json").read_text(encoding="utf-8"))
    for name, waves in (("pilot", pilot_plan()), ("eval", evaluation_plan())):
        path = directory / f"ls02-{name}.json"
        if path.read_bytes() != _plan_bytes(waves):
            problems.append(f"{path.name} differs from the generator")
    record = freeze_record({n: (directory / f"ls02-{n}.json", w)
                            for n, w in (("pilot", pilot_plan()), ("eval", evaluation_plan()))})
    for key, value in record.items():
        if canonical(frozen.get(key)) != canonical(value):
            problems.append(f"frozen {key} differs")
    return problems


# --- matched rendering -------------------------------------------------------------------------------

def parity(metas):
    """Compare rendered metadata of matched variants at the same instance and window."""
    groups = defaultdict(dict)
    for m in metas:
        key = (base(m["family"]), m["seed"], m["depth"], m["lang"], m["split"], m["window"])
        groups[key].setdefault(m["family"], m)
    pairs = []
    for key, members in sorted(groups.items()):
        ref = members.get(key[0])
        for family, other in sorted(members.items()):
            if ref is None or family == key[0]:
                continue
            anchors = {a["ref"]: a for a in ref["evidence"]}
            moved = [abs(a["token"] - anchors[a["ref"]]["token"]) for a in other["evidence"]
                     if a["ref"] in anchors and a["target"] == anchors[a["ref"]]["target"]]
            pairs.append(dict(a=key[0], b=family, seed=key[1], depth=key[2], window=key[5],
                              prompt_delta=other["prompt_n"] - ref["prompt_n"],
                              anchor_delta_max=max(moved, default=None),
                              target_anchor_delta=abs(next(a["token"] for a in other["evidence"] if a["target"] == key[2])
                                                      - next(a["token"] for a in ref["evidence"] if a["target"] == key[2])),
                              same_expected=other["expected"] == ref["expected"],
                              same_sources=other["sources"] == ref["sources"],
                              source_token_delta=sum(n for _, n in other["sources"]) - sum(n for _, n in ref["sources"])))
    return dict(pairs=len(pairs), max_abs_prompt_delta=max((abs(p["prompt_delta"]) for p in pairs), default=None),
                max_target_anchor_delta=max((p["target_anchor_delta"] for p in pairs), default=None),
                identical_sources=sum(p["same_sources"] for p in pairs),
                oracle_mismatches=sum(not p["same_expected"] for p in pairs), details=pairs)


class ByteCodec:
    """One ID per UTF-8 byte. Checks layout and matching, never a model's token counts."""

    def text(self, text):
        return list(text.encode("utf-8"))

    def decode(self, tokens):
        return bytes(tokens).decode("utf-8", errors="replace")

    def chat(self, messages):
        return self.text("\n".join(f"{r['role']}\n{r['content']}" for r in messages))


def render(corpus, plan, codec=None, windows=None):
    renderer = Renderer(corpus, codec or ByteCodec())
    metas = []
    for w in read_plan(plan):
        if windows and w.window not in windows:
            continue
        for case in w.cases():
            metas.append(renderer.prepare(case, w.window, w.reserve).meta)
    return parity(metas)


# --- outcome categories ------------------------------------------------------------------------------

RECORD = re.compile(r"registry / (\S+) / (\w+) / key=(V\d+)")
MULTI = re.compile(r"/ (release|debug) / (K\d+)=(V\d+)")


def roles(case):
    """Map every value in the rendered records to the role of its record."""
    prefix, records, _, _, _ = scenario(case, {})
    ticket = prefix.split("\n", 1)[0]
    out = {}
    for _, _, block in records:
        for ident, env, value in RECORD.findall(block):
            kind = ("staging" if env == "staging" else "archive" if ident.endswith("-archive")
                    else "B" if ident.endswith("-B") else "target")
            related = ident.startswith(ticket)
            out[value] = kind + ("" if related or kind == "target" else "_renamed")
        for kind, key, value in MULTI.findall(block):
            out[value] = f"{kind}:{key}"
    return out


def _parse(text):
    def unique(items):
        if len(dict(items)) != len(items):
            raise ValueError("duplicate key")
        return dict(items)

    for candidate, fenced in ((text, False), (None, True)):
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
    """One category per request plus field labels. Format errors are kept apart from content."""
    if row is None or not row.get("submitted", row["status"] in ("ok", "truncated", "empty", "unexpected_tool")):
        return dict(category="unsent", fields={})
    if row["status"] == "truncated" or row.get("truncated"):
        return dict(category="truncated", fields={})
    if row["status"] != "ok":
        return dict(category="invalid", fields={})
    if not row.get("cache_expected", True):
        return dict(category="cache_mismatch", fields={})
    answer, fenced = _parse(row["text"])
    if answer is None:
        return dict(category="unparseable", fields={})
    if set(answer) != set(expected):
        return dict(category="wrong_keys", fields={})
    known = roles(Case(family, seed, depth, lang, split=split))
    labels = {}
    for key, want in expected.items():
        got = answer[key]
        value = got if isinstance(got, str) else str(got)
        if value == want:
            labels[key] = "exact"
        elif value == "UNKNOWN":
            labels[key] = "false_abstention"
        elif value in known:
            labels[key] = ("false_positive:" if want == "UNKNOWN" else "distractor:") + known[value]
        else:
            labels[key] = "fabricated"
    kinds = {v.split(":")[0] for v in labels.values()}
    for category in ("fabricated", "false_positive", "distractor", "false_abstention"):
        if category in kinds:
            return dict(category=category, fields=labels)
    plain = all(isinstance(v, str) for v in answer.values())
    return dict(category="exact" if not fenced and plain else "format", fields=labels)


# --- analysis ----------------------------------------------------------------------------------------

def _rows(directory):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))

    def read(name):
        path = directory / (name + ".jsonl")
        with path.open(encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    return manifest, {g["id"]: g for g in read("groups")}, {c["group"]: c for c in read("cases")}, \
        {r["group"]: r for r in read("requests")}


def collect(plan, runs):
    """Join frozen waves with the first submitted attempt across ordered run directories."""
    waves = {vars(w)["id"]: vars(w) for w in read_plan(plan)}
    seen, repeats = {}, Counter()
    for directory in runs:
        manifest, groups, cases, requests = _rows(directory)
        if manifest.get("version") != VERSION:
            raise ValueError("wrong protocol")
        for spec in manifest["plan"]:
            if canonical(waves.get(spec["id"])) != canonical(spec):
                raise ValueError(f"wave {spec['id']} is not in the frozen plan")
            row = requests.get(spec["id"])
            attempt = dict(group=groups.get(spec["id"]), case=cases.get(spec["id"]), request=row)
            if spec["id"] in seen and seen[spec["id"]]["request"] is not None and \
                    seen[spec["id"]]["request"].get("submitted", True):
                repeats[spec["id"]] += row is not None
                continue
            seen[spec["id"]] = attempt
    return waves, seen, repeats


def _outcome(wave, attempt):
    expected = scenario(Case(wave["family"], wave["seed"], wave["depth"], wave["lang"], split=wave["split"]), {})[-1]
    case = (attempt or {}).get("case")
    if case and case["expected"] != expected:
        raise ValueError(f"recorded answer key differs for {wave['id']}")
    result = classify(wave["family"], wave["seed"], wave["depth"], wave["lang"], wave["split"], expected,
                      (attempt or {}).get("request"))
    row = (attempt or {}).get("request") or {}
    score = row.get("score", {})
    result.update(strict=result["category"] == "exact", content=result["category"] in ("exact", "format"),
                  f1=score.get("f1") if result["category"] not in ("unsent",) else None,
                  meta=case)
    return result


def _select(wave, sel):
    return all(wave[k] in (v if isinstance(v, list) else [v]) for k, v in sel.items())


def _rate(n, k):
    bounds = wilson(k, n)
    return dict(n=n, passed=k, rate=k / n if n else None, wilson95=list(bounds) if bounds else None)


def _newcombe(a, b):
    """Hybrid score interval for the unpaired difference b − a."""
    if not a["n"] or not b["n"]:
        return None
    (la, ua), (lb, ub) = a["wilson95"], b["wilson95"]
    pa, pb = a["rate"], b["rate"]
    d = pb - pa
    return [d - math.sqrt((pb - lb) ** 2 + (ua - pa) ** 2), d + math.sqrt((ub - pb) ** 2 + (pa - la) ** 2)]


def summarize_cell(items):
    counts = Counter(o["category"] for o in items)
    fields = Counter(label for o in items for label in o["fields"].values())
    submitted = [o for o in items if o["category"] != "unsent"]
    f1 = [o["f1"] for o in submitted if o["f1"] is not None]
    return dict(planned=len(items), unsent=counts["unsent"], submitted=len(submitted),
                categories=dict(sorted(counts.items())), field_labels=dict(sorted(fields.items())),
                exact=_rate(len(submitted), sum(o["strict"] for o in submitted)),
                content=_rate(len(submitted), sum(o["content"] for o in submitted)),
                format_only=counts["format"], false_positive=counts["false_positive"],
                fabricated=counts["fabricated"], truncated=counts["truncated"],
                invalid=counts["invalid"] + counts["cache_mismatch"],
                mean_f1=sum(f1) / len(f1) if f1 else None)


def analyze(plan, runs, contrast_list=None):
    waves, attempts, repeats = collect(plan, runs)
    outcomes = {wid: _outcome(w, attempts.get(wid)) for wid, w in waves.items()}
    cells_out = defaultdict(list)
    pooled = defaultdict(list)
    for wid, w in waves.items():
        cells_out[(w["split"], w["family"], w["window"], w["depth"])].append(outcomes[wid])
        # Depths are distinct instances. Windows repeat an instance and are never pooled.
        pooled[(w["split"], w["family"], w["window"])].append(outcomes[wid])
    results = []
    for spec in contrast_list if contrast_list is not None else contrasts():
        results.append(_contrast(spec, waves, outcomes))
    metas = [o["meta"] for o in outcomes.values() if o["meta"]]
    return dict(protocol=PROTOCOL, runs=[Path(r).name for r in runs], repeats_ignored=dict(repeats),
                cells=[dict(split=k[0], family=k[1], window=k[2], depth=k[3], **summarize_cell(v))
                       for k, v in sorted(cells_out.items())],
                pooled_over_depth=[dict(split=k[0], family=k[1], window=k[2], **summarize_cell(v))
                                   for k, v in sorted(pooled.items())],
                contrasts=results, parity={k: v for k, v in parity(metas).items() if k != "details"})


def _contrast(spec, waves, outcomes):
    a = {wid: w for wid, w in waves.items() if _select(w, spec["a"])}
    b = {wid: w for wid, w in waves.items() if _select(w, spec["b"])}
    out = dict(spec)
    if spec["kind"] == "unpaired":
        for metric in ("strict", "content"):
            ra, rb = ([outcomes[i] for i in side if outcomes[i]["category"] != "unsent"] for side in (a, b))
            sa, sb = _rate(len(ra), sum(o[metric] for o in ra)), _rate(len(rb), sum(o[metric] for o in rb))
            out[metric] = dict(a=sa, b=sb, difference_ci95=_newcombe(sa, sb))
        return out
    fixed = [k for k in ("family", "window", "depth") if spec["a"].get(k) == spec["b"].get(k)]

    def key(w):
        return (w["seed"], w["lang"], w["split"], base(w["family"])) + tuple(w[k] for k in fixed)

    left = {key(w): i for i, w in a.items()}
    pairs = [(left[key(w)], i) for i, w in b.items() if key(w) in left]
    for metric in ("strict", "content"):
        table, missing = Counter(), 0
        for i, j in pairs:
            x, y = outcomes[i], outcomes[j]
            if "unsent" in (x["category"], y["category"]):
                missing += 1
                continue
            table[x[metric], y[metric]] += 1
        n = sum(table.values())
        only_a, only_b = table[True, False], table[False, True]
        out[metric] = dict(pairs=n, missing=missing, both_pass=table[True, True], only_a=only_a, only_b=only_b,
                           both_fail=table[False, False],
                           a=_rate(n, table[True, True] + only_a), b=_rate(n, table[True, True] + only_b),
                           difference=(only_b - only_a) / n if n else None, mcnemar_p=mcnemar(only_a, only_b))
    return out


def tail(plan, runs, block=None):
    """Frozen waves without a submitted attempt, in their original order."""
    waves, attempts, _ = collect(plan, runs)
    done = {wid for wid, a in attempts.items() if a["request"] is not None and a["request"].get("submitted", True)}
    return [w for wid, w in waves.items() if wid not in done and block in (None, w["block"])]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="write the frozen plans to a new directory").add_argument("--out", type=Path, required=True)
    sub.add_parser("check", help="compare a frozen directory with the generator").add_argument("directory", type=Path)
    rend = sub.add_parser("render", help="render a plan with a byte tokenizer and compare matched variants")
    rend.add_argument("--corpus", type=Path, required=True)
    rend.add_argument("--plan", type=Path, required=True)
    rend.add_argument("--window", type=int, action="append")
    for name, text in (("tail", "write unsent waves of a frozen plan to a new file"),
                       ("analyze", "grade closed runs against a frozen plan")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--plan", type=Path, required=True)
        cmd.add_argument("runs", type=Path, nargs="*")
        cmd.add_argument("--out", type=Path, required=name == "tail")
        if name == "tail":
            cmd.add_argument("--block", help="keep only one block, e.g. primary")
    args = parser.parse_args(argv)
    if args.cmd == "plan":
        record = write(args.out)
        print(canonical({k: dict(sha256=v["sha256"], waves=v["waves"]) for k, v in record["plans"].items()}))
    elif args.cmd == "check":
        problems = check(args.directory)
        if problems:
            parser.exit(1, "\n".join(problems) + "\n")
        print("frozen plan matches the generator")
    elif args.cmd == "render":
        print(canonical(render(Corpus(args.corpus), args.plan, windows=args.window)))
    elif args.cmd == "tail":
        rest = tail(args.plan, args.runs, args.block)
        if not rest:
            parser.exit(0, "no unsent waves\n")
        with args.out.open("xb") as f:
            f.write(_plan_bytes(rest))
        print(canonical(dict(waves=len(rest))))
    else:
        result = canonical(analyze(args.plan, args.runs))
        if args.out:
            with args.out.open("x", encoding="utf-8") as f:
                f.write(result + "\n")
        else:
            print(result)


if __name__ == "__main__":
    main()
