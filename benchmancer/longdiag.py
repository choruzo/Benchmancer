"""LS-02 retrieval diagnostics: the frozen plan.

Nothing here contacts a server. `plan` regenerates the versioned pilot and
evaluation plans and their freeze record, and `check` compares a directory with
the generator. The analysis lives in `benchmancer.ls02_analysis`, versioned
separately so that corrections to it do not change the frozen plan. For
compatibility, its functions are still importable from this module and the
`render`, `tail` and `analyze` subcommands are forwarded to it.

The campaign is exploratory: 10 seeds per cell estimate effects and rank
hypotheses. It is not a statistical certification (see CERTIFICATION).
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from .longcases import CORPUS_SHA256, DEPTHS, SIDE_GAP, VARIANTS, VERSION, Case, canonical, scenario, sha
from .longserve import read_plan

PROTOCOL = "ls02-diagnostics-4"
ORDER_SEED = 31_2027_0101
SPACING = 12          # minimum waves between two evaluation waves that share source order and values
PILOT_SPACING = 4     # the pilot has fewer waves and larger groups of siblings
SEEDS_PER_CELL = 10
RESERVE = 512
K = 1024
LOOKUPS = ("lookup", "lookup_distinct", "lookup_nostaging", "lookup_unrelated", "lookup_keyless",
           "lookup_before", "lookup_after", "lookup_alias", "lookup_aliasdef", "lookup_glossary", "lookup_lexical")
ABSENTS = ("absent", "absent_distinct", "absent_nostaging", "absent_unrelated", "absent_keyless",
           "absent_before", "absent_after")
MULTIS = ("multi2", "multi4", "multi8")
BLOCKS = ("core", "length")
ES_BLOCK = "es"
# Observed cache probes. Never part of a quality cell or contrast.
CACHE_REUSE_BLOCK = "cache-reuse"
STATISTICAL_CLAIM = ("exploratory: 10 seeds per cell estimate effects and rank hypotheses; "
                     "this campaign is not a statistical certification")
LATE = [50, 75, 95]
SIDED = [25, 50, 75]

# Calibrated on sweep-2027-01-01: median wall time of a single-session wave per
# window (about 14 output tokens included), mean gap between waves and the
# sampling padding, which the runner adds once before and once after a run.
WAVE_S = {8 * K: 1.90, 16 * K: 3.74, 32 * K: 7.48, 64 * K: 15.17, 128 * K: 31.19}
GAP_S, RUN_PADDING_S, DECODE_TPS, BASE_TOKENS = 0.06, 10.0, 200, 14
OUTPUT_TOKENS = {"multi2": 30, "multi4": 68, "multi8": 130, "join": 24}
# 1.14 MB of cases, groups, requests and events for 125 waves; 3.56 MB of samples in 0.42 h.
RECORDS_KB_PER_WAVE, MANIFEST_KB_PER_WAVE, SAMPLES_MB_PER_HOUR, CORPUS_MB = 9.2, 0.3, 8.5, 12.5

# Pilot gate for requests that require a cold cache. Calibrated on the 125 cold
# requests of sweep-2027-01-01: cache_n and cached_tokens were always 0, prompt_n
# always equalled the rendered prompt, and prefill ran at 3962 to 4536 tokens/s.
# A cold request must show all of the following. Hidden reuse of about 20% of the
# prompt or more lifts the apparent prefill rate above the ceiling.
# The rate ceiling applies to the reported prefill rate and to rendered tokens / TTFT.
CACHE_CHECK = dict(cache_n=0, cached_tokens=0, prompt_n_equals_rendered=True, max_prefill_tokens_per_s=5500,
                   pilot_max_failures=0,
                   on_failure=("stop; do not start the evaluation; disable prompt retention on the dedicated "
                               "instance only (never on production); repeat the whole pilot in a new run "
                               "directory and require zero failures; spacing between waves is never accepted "
                               "as evidence of a cold cache"))

# Documented, not frozen and not executed. A later protocol must freeze it first.
CERTIFICATION = dict(
    status="specification only: not frozen, not executed, no plan file",
    seeds_per_cell=">= 30 distinct seeds per certified cell",
    seeds="drawn from a new namespace, disjoint from every exploratory, pilot and ES-subset seed of this protocol",
    cells="only cells whose exploratory result motivates a claim, fixed before any certification wave runs",
    intervals="Wilson 95% per cell; Newcombe method 10 for paired and hybrid score for unpaired differences",
    acceptance=("preregistered per claim before the run: the metric, the threshold (for example a Wilson lower "
                "bound above a stated rate, or a difference interval excluding 0), the multiplicity correction "
                "and the stop rules"),
    identity="the same expected_run identity, parity limits and cache gate as the exploratory campaign",
)

# Preregistered tokenization parity limits for matched pairs (gate 2 and exclusion).
PARITY = dict(prompt_delta_fraction=0.0025, target_anchor_delta_fraction=0.001, target_anchor_delta_min=16,
              flag_excluded_fraction=0.10)

# What every run combined in one analysis must show. None means: not preset, but
# identical across all combined runs. `instance` comes from ls02-instance.json.
EXPECTED_RUN = dict(
    version=VERSION, corpus_sha256=CORPUS_SHA256,
    request=dict(model="qwen4", temperature=0, reasoning_effort="none", loop_guard=False),
    health=dict(model="qwen4", max_context=260096, version="0.4.1"),
    engine=dict(engine_kind="qwen4", version="qwen4-native", model="Qwen4", ctx=260096),
    sensors=dict(power_cap_uw=250000000),
    instance=dict(weights_sha256=None, quantization="IQ3_XXS", tokenizer_sha256=None, chat_template_sha256=None),
    agree=["profile", "engine", "health", "rendered_suffix_ids", "serving"],
)


def base(family):
    for suffix in VARIANTS:
        if family.endswith(suffix):
            return family.removesuffix(suffix)
    return family


def competitor_side(family, depth):
    """Side of the non-target record with the question's exact ticket, or None."""
    prefix, records, _, _, _ = scenario(Case(family, 1, depth), {})
    ticket = prefix.split("\n", 1)[0]
    sides = {("before" if pos < depth else "after") for pos, _, block in records
             if f"registry / {ticket} / " in block and f"registry / {ticket} / production /" not in block
             and f"registry / {ticket} / live /" not in block}
    if len(sides) > 1:
        raise ValueError("several exact-ticket competitors")
    return next(iter(sides), None)


def keyed_sides(family, depth):
    """Sides, in record order, of every keyed record other than the target.

    An empty tuple means no competing key exists. A pattern that changes with the
    depth means that a keyed distractor moves across the target with it.
    """
    prefix, records, _, _, _ = scenario(Case(family, 1, depth), {})
    ticket = prefix.split("\n", 1)[0]
    return tuple("before" if pos < depth else "after" for pos, _, block in sorted(records)
                 if "key=" in block and f"registry / {ticket} / production /" not in block
                 and f"registry / {ticket} / live /" not in block)


def cells():
    """Preregistered cells. Each block is self-contained and uses its own seeds."""
    out, seen = [], set()

    def add(block, families, windows, depths):
        for family in families:
            for window in windows:
                for depth in depths:
                    if (block, family, window, depth) not in seen:
                        seen.add((block, family, window, depth))
                        out.append(dict(block=block, family=family, window=window, depth=depth))

    add("core", ("lookup", "lookup_distinct", "lookup_nostaging", "lookup_unrelated", "lookup_keyless"),
        (32 * K,), DEPTHS)
    add("core", ("lookup_before", "lookup_after"), (32 * K,), SIDED)
    add("core", ("lookup_alias", "lookup_aliasdef", "lookup_glossary", "lookup_lexical"), (32 * K,), LATE)
    add("core", ("absent", "absent_distinct", "absent_nostaging", "absent_unrelated", "absent_keyless"),
        (32 * K,), DEPTHS)
    add("core", ("absent_before", "absent_after"), (32 * K,), SIDED)
    add("core", MULTIS + ("join",), (32 * K,), LATE)
    add("length", ("lookup_keyless",), (8 * K, 16 * K, 32 * K, 64 * K, 128 * K), LATE)
    add("length", ("lookup", "lookup_unrelated", "absent_keyless"), (8 * K, 32 * K, 128 * K), LATE)
    add("length", ("absent", "absent_unrelated"), (128 * K,), LATE)
    add("length", ("lookup_before", "lookup_after"), (128 * K,), [50, 75])
    return out


# The ES/EN subset: one or two cells per primary mechanism, each run in both languages
# with the seeds of the evaluation block that holds the same cell.
ES_CELLS = (
    ("abstention", "absent_keyless", 32 * K, LATE, "core"),
    ("exact_id_wrong_env", "lookup", 32 * K, LATE, "core"),
    ("exact_id_wrong_env", "lookup_nostaging", 32 * K, LATE, "core"),
    ("partial_identifier", "lookup_unrelated", 32 * K, LATE, "core"),
    ("position", "lookup_keyless", 32 * K, [5, 25, 75, 95], "core"),
    ("length", "lookup_keyless", 8 * K, LATE, "length"),
    ("length", "lookup_keyless", 128 * K, LATE, "length"),
    ("values", "multi2", 32 * K, LATE, "core"),
    ("values", "multi8", 32 * K, LATE, "core"),
)


def seeds(name, n):
    """Distinct seven-digit seeds. The exploratory sweep used small seeds such as 201 and 301."""
    return sorted(random.Random(f"{PROTOCOL}/{name}").sample(range(1_000_000, 10_000_000), n))


def seed_sets():
    chosen = dict(core=seeds("core", SEEDS_PER_CELL), length=seeds("length", SEEDS_PER_CELL), pilot=seeds("pilot", 3))
    values = [s for v in chosen.values() for s in v]
    if len(values) != len(set(values)):
        raise ValueError("seed sets overlap")
    return chosen


def _wave(prefix, i, split, block, family, window, depth, seed, cache="cold", lang="en"):
    suffix = "" if lang == "en" else f"-{lang}"
    return dict(id=f"{prefix}{i:04d}-{family}-{window // K}k-d{depth}-s{seed}{suffix}", split=split, block=block,
                family=family, window=window, depth=depth, seed=seed, lang=lang, sessions=1,
                cache=cache, reserve=RESERVE)


def _salt(w):
    return Case(w["family"], w["seed"], w["depth"], w["lang"], split=w["split"]).salt


def _spaced(waves, rng, gap, last):
    """Shuffle while keeping waves that share a source order more than GAP positions apart."""
    for _ in range(500):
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
    chosen = seed_sets()
    order, last = [], {"_n": 0}
    for block in BLOCKS:
        rows = [dict(family=c["family"], window=c["window"], depth=c["depth"], seed=s, split="eval",
                     lang="en", block=block) for c in cells() if c["block"] == block for s in chosen[block]]
        order += _spaced(rows, rng, SPACING, last)
    return [_wave("e", i + 1, "eval", w["block"], w["family"], w["window"], w["depth"], w["seed"])
            for i, w in enumerate(order)]


def pilot_plan():
    """Every planned family at 75% for 8K, 32K and 128K, one seed per window, spaced.

    Two observed cache probes close the pilot: an immediate repeat of the last cold
    wave and a repeat of the first one, the latter measuring how long prompts are kept.
    """
    rng = random.Random(f"{ORDER_SEED}/pilot")
    chosen = seed_sets()["pilot"]
    families = LOOKUPS + ABSENTS + MULTIS + ("join",)
    rows = [dict(family=f, window=w, depth=75, seed=s, split="pilot", lang="en", block="pilot")
            for w, s in zip((8 * K, 32 * K, 128 * K), chosen) for f in families]
    order = _spaced(rows, rng, PILOT_SPACING, {"_n": 0})
    order += [dict(order[-1], block=CACHE_REUSE_BLOCK, cache="observe"),
              dict(order[0], block=CACHE_REUSE_BLOCK, cache="observe")]
    return [_wave("p", i + 1, "pilot", w["block"], w["family"], w["window"], w["depth"], w["seed"],
                  w.get("cache", "cold")) for i, w in enumerate(order)]


def es_plan():
    """The paired ES/EN subset. Both languages of an instance run in the same block and plan.

    Seeds, windows, depths and the answer key are those of the evaluation cell; only
    the system instructions and the question are translated.
    """
    rng = random.Random(f"{ORDER_SEED}/{ES_BLOCK}")
    chosen = seed_sets()
    rows = [dict(family=f, window=w, depth=d, seed=s, split="eval", lang=lang, block=ES_BLOCK)
            for _, f, w, depths, source in ES_CELLS for d in depths for s in chosen[source] for lang in ("en", "es")]
    order = _spaced(rows, rng, SPACING, {"_n": 0})
    return [_wave("s", i + 1, "eval", w["block"], w["family"], w["window"], w["depth"], w["seed"], lang=w["lang"])
            for i, w in enumerate(order)]


def contrasts():
    """Preregistered comparisons. One primary per mechanism (Holm), the rest secondary (BH).

    Abstention contrasts use the lenient metric, so an `unknown` in another letter
    case counts as abstention, as the interpretation table states.
    """
    out = []

    def add(name, mechanism, kind, a, b=None, tier="secondary", metric="content", **extra):
        spec = dict(name=name, mechanism=mechanism, tier=tier, kind=kind, metric=metric, a=a, b=b, **extra)
        # Across all depths a contrast touches, on either side, per family.
        depths = defaultdict(set)
        for side in (a, b) if b else (a,):
            depths[side["family"]].update(side["depth"] if isinstance(side["depth"], list) else [side["depth"]])
        spec["keyed_sides_vary"] = any(len({keyed_sides(f, d) for d in ds}) > 1 for f, ds in depths.items())
        out.append(spec)

    def sel(family, window=32 * K, depth=None, block="core", lang=None):
        out = dict(block=block, family=family, window=window, depth=depth if depth is not None else LATE)
        return out if lang is None else dict(out, lang=lang)

    # Primary, one per mechanism.
    add("abstention/absent_keyless/32k", "abstention", "binomial", sel("absent_keyless", depth=list(DEPTHS)),
        tier="primary", metric="lenient", p0=0.8, alternative="less")
    add("exact_id_wrong_env/lookup/32k", "exact_id_wrong_env", "paired", sel("lookup"), sel("lookup_nostaging"),
        tier="primary")
    add("partial_id_competitor/lookup/32k", "partial_identifier", "paired", sel("lookup_nostaging"),
        sel("lookup_unrelated"), tier="primary")
    add("target_depth/lookup_keyless/32k", "position", "unpaired", sel("lookup_keyless", depth=[5, 25]),
        sel("lookup_keyless", depth=[75, 95]), tier="primary")
    add("length/lookup_keyless/8k-vs-128k", "length", "paired", sel("lookup_keyless", 8 * K, block="length"),
        sel("lookup_keyless", 128 * K, block="length"), tier="primary")
    add("values/multi2-vs-multi8/32k", "values", "unpaired", sel("multi2"), sel("multi8"), tier="primary")
    # Abstention and identifier similarity.
    add("abstention/absent_unrelated/32k", "abstention", "binomial", sel("absent_unrelated", depth=list(DEPTHS)),
        metric="lenient", p0=0.8, alternative="less")
    add("keyed_anchor/absent/32k", "abstention", "paired", sel("absent_unrelated", depth=list(DEPTHS)),
        sel("absent_keyless", depth=list(DEPTHS)), metric="lenient")
    add("keyed_anchor/absent/128k", "abstention", "paired", sel("absent_unrelated", 128 * K, block="length"),
        sel("absent_keyless", 128 * K, block="length"), metric="lenient")
    add("exact_id_wrong_env/lookup/32k-early", "exact_id_wrong_env", "paired", sel("lookup", depth=[5, 25]),
        sel("lookup_nostaging", depth=[5, 25]))
    add("exact_id_wrong_env/absent/32k", "exact_id_wrong_env", "paired", sel("absent"), sel("absent_nostaging"),
        metric="lenient")
    add("near_id_competitor/lookup/32k", "partial_identifier", "paired", sel("lookup"), sel("lookup_distinct"))
    add("no_similar_id/lookup/32k", "partial_identifier", "paired", sel("lookup"), sel("lookup_unrelated"))
    add("suffix_near_id/absent/32k", "partial_identifier", "paired", sel("absent_nostaging"), sel("absent_unrelated"),
        metric="lenient")
    add("one_character/absent/32k", "partial_identifier", "paired", sel("absent"), sel("absent_distinct"),
        metric="lenient")
    # `live` counts as production only where the instructions define it (_aliasdef).
    # _glossary adds the same definition to the plain case, so the pair isolates the label.
    # The undefined _alias cell is descriptive: an UNKNOWN there is a convention, not a failure.
    add("semantic_alias/lookup/32k", "partial_identifier", "paired", sel("lookup_glossary"), sel("lookup_aliasdef"))
    add("alias_definition_text/lookup/32k", "partial_identifier", "paired", sel("lookup"), sel("lookup_glossary"))
    add("lexical_competitor/lookup/32k", "partial_identifier", "paired", sel("lookup"), sel("lookup_lexical"))
    add("renamed_keys/lookup/32k", "position", "paired", sel("lookup_unrelated", depth=list(DEPTHS)),
        sel("lookup_keyless", depth=list(DEPTHS)))
    add("no_similar_id/lookup/128k", "partial_identifier", "paired", sel("lookup", 128 * K, block="length"),
        sel("lookup_unrelated", 128 * K, block="length"))
    add("any_similar_id/absent/128k", "partial_identifier", "paired", sel("absent", 128 * K, block="length"),
        sel("absent_unrelated", 128 * K, block="length"), metric="lenient")
    # Competitor side at a fixed 20-point gap, oriented before -> after. 50% (30 vs 70) is
    # the principal reading. 25% and 75% reach the window edges (5 or 95) and are reported
    # separately, together with the heterogeneity across depths, never pooled.
    for family in ("lookup", "absent"):
        metric = "lenient" if family == "absent" else "content"
        for depth in SIDED:
            add(f"competitor_side/{family}/32k-d{depth}", "position", "paired", sel(family + "_before", depth=[depth]),
                sel(family + "_after", depth=[depth]), metric=metric, group=f"competitor_side/{family}/32k",
                reading="principal" if depth == 50 else "edge")
    for depth in (50, 75):
        add(f"competitor_side/lookup/128k-d{depth}", "position", "paired",
            sel("lookup_before", 128 * K, [depth], "length"), sel("lookup_after", 128 * K, [depth], "length"),
            group="competitor_side/lookup/128k", reading="principal" if depth == 50 else "edge")
    add("target_depth/lookup_unrelated/32k", "position", "unpaired", sel("lookup_unrelated", depth=[5, 25]),
        sel("lookup_unrelated", depth=[75, 95]))
    add("target_depth/lookup/32k", "position", "unpaired", sel("lookup", depth=[5, 25]), sel("lookup", depth=[75, 95]))
    # Length: the same instances re-rendered. All arms of a family share the 8K arm.
    for window in (16 * K, 32 * K, 64 * K):
        add(f"length/lookup_keyless/8k-vs-{window // K}k", "length", "paired",
            sel("lookup_keyless", 8 * K, block="length"), sel("lookup_keyless", window, block="length"))
    for family in ("lookup", "lookup_unrelated", "absent_keyless"):
        for window in (32 * K, 128 * K):
            add(f"length/{family}/8k-vs-{window // K}k", "length", "paired", sel(family, 8 * K, block="length"),
                sel(family, window, block="length"), metric="lenient" if family.startswith("absent") else "content")
    # Multiple values, overall and for the record at the requested depth only.
    add("values/multi2-vs-multi4/32k", "values", "unpaired", sel("multi2"), sel("multi4"))
    add("values/multi4-vs-multi8/32k", "values", "unpaired", sel("multi4"), sel("multi8"))
    add("values_at_target/multi2-vs-multi8/32k", "values", "unpaired", sel("multi2"), sel("multi8"), metric="field:K0")
    # ES/EN subset, exploratory and adjusted apart (BH within the tier): the same
    # instance in each language (McNemar), then each mechanism contrast per language.
    es = dict(block=ES_BLOCK)
    for mechanism, family, window, depths, _ in ES_CELLS:
        metric = "lenient" if family.startswith("absent") else "content"
        add(f"language/{family}/{window // K}k", mechanism, "paired", sel(family, window, depths, lang="en", **es),
            sel(family, window, depths, lang="es", **es), tier="exploratory", metric=metric, group="language")
    for lang in ("en", "es"):
        add(f"language_{lang}/exact_id_wrong_env/lookup/32k", "exact_id_wrong_env", "paired",
            sel("lookup", lang=lang, **es), sel("lookup_nostaging", lang=lang, **es), tier="exploratory")
        add(f"language_{lang}/partial_id_competitor/lookup/32k", "partial_identifier", "paired",
            sel("lookup_nostaging", lang=lang, **es), sel("lookup_unrelated", lang=lang, **es), tier="exploratory")
        add(f"language_{lang}/target_depth/lookup_keyless/32k", "position", "unpaired",
            sel("lookup_keyless", depth=[5, 25], lang=lang, **es), sel("lookup_keyless", depth=[75, 95], lang=lang, **es),
            tier="exploratory")
        add(f"language_{lang}/length/lookup_keyless/8k-vs-128k", "length", "paired",
            sel("lookup_keyless", 8 * K, lang=lang, **es), sel("lookup_keyless", 128 * K, lang=lang, **es),
            tier="exploratory")
        add(f"language_{lang}/values/multi2-vs-multi8/32k", "values", "unpaired", sel("multi2", lang=lang, **es),
            sel("multi8", lang=lang, **es), tier="exploratory")
        add(f"language_{lang}/abstention/absent_keyless/32k", "abstention", "binomial",
            sel("absent_keyless", lang=lang, **es), tier="exploratory", metric="lenient", p0=0.8, alternative="less")
    return out


def _select(wave, selector):
    return all(wave[k] in (v if isinstance(v, list) else [v]) for k, v in selector.items())


def pair_key(spec, wave):
    """Pairs share instance and block, plus every selector field that both sides fix alike."""
    fixed = [k for k in ("family", "window", "depth") if spec["a"].get(k) == spec["b"].get(k)]
    # A language contrast pairs the EN and ES twins of one instance.
    lang = () if spec["a"].get("lang") != spec["b"].get("lang") else (wave["lang"],)
    return (wave["seed"],) + lang + (wave["split"], wave["block"], base(wave["family"])) + tuple(wave[k] for k in fixed)


def pairs(spec, waves):
    """(a, b) wave IDs of a paired contrast, in frozen order."""
    left = {}
    for w in waves:
        if _select(w, spec["a"]):
            left[pair_key(spec, w)] = w["id"]
    return [(left[pair_key(spec, w)], w["id"]) for w in waves if _select(w, spec["b"]) and pair_key(spec, w) in left]


def _wave_seconds(w):
    return WAVE_S[w["window"]] + (OUTPUT_TOKENS.get(w["family"], BASE_TOKENS) - BASE_TOKENS) / DECODE_TPS + GAP_S


def estimate(waves, runs=1):
    """Serial duration from the sweep's measured wave times. Padding applies once per run."""
    by_window = defaultdict(lambda: dict(waves=0, seconds=0.0))
    for w in waves:
        row = by_window[w["window"]]
        row["waves"] += 1
        row["seconds"] += _wave_seconds(w)
    total = sum(r["seconds"] for r in by_window.values()) + runs * RUN_PADDING_S
    hours = total / 3600
    return dict(requests=sum(w["sessions"] for w in waves), waves=len(waves),
                by_window={str(k): dict(v, seconds=round(v["seconds"])) for k, v in sorted(by_window.items())},
                seconds=round(total), hours=round(hours, 2), pessimistic_hours=round(1.5 * hours, 2),
                run_mb=round(len(waves) * (RECORDS_KB_PER_WAVE + MANIFEST_KB_PER_WAVE) / 1024 + hours * SAMPLES_MB_PER_HOUR, 1),
                corpus_mb=CORPUS_MB,
                assumptions=dict(wave_s={str(k): v for k, v in WAVE_S.items()}, gap_s=GAP_S,
                                 run_padding_s=RUN_PADDING_S, decode_tps=DECODE_TPS, base_tokens=BASE_TOKENS,
                                 output_tokens=OUTPUT_TOKENS, records_kb_per_wave=RECORDS_KB_PER_WAVE,
                                 samples_mb_per_hour=SAMPLES_MB_PER_HOUR))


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
    return dict(protocol=PROTOCOL, case_version=VERSION, corpus_sha256=CORPUS_SHA256, modules=modules,
                order_seed=ORDER_SEED, spacing=SPACING, pilot_spacing=PILOT_SPACING, side_gap=SIDE_GAP,
                seeds_per_cell=SEEDS_PER_CELL, repeats_per_seed=1, reserve=RESERVE, seeds=seed_sets(),
                cells=cells(), cell_counts=dict(Counter(c["block"] for c in cells())), plans=plans,
                es_cells=[dict(mechanism=m, family=f, window=w, depths=d, seeds_from=b, langs=["en", "es"])
                          for m, f, w, d, b in ES_CELLS],
                es_translated=dict(translated=["system instructions", "question"],
                                   unchanged=["records", "repository sources", "identifiers", "values",
                                              "answer key", "JSON keys", "the word UNKNOWN"]),
                contrasts=contrasts(), parity=PARITY, cache_check=CACHE_CHECK, cache_reuse_block=CACHE_REUSE_BLOCK,
                statistical_claim=STATISTICAL_CLAIM, certification=CERTIFICATION,
                expected_run=dict(EXPECTED_RUN, modules=modules))


def _files(directory):
    return {name: (Path(directory) / f"ls02-{name}.json", waves)
            for name, waves in (("pilot", pilot_plan()), ("eval", evaluation_plan()), (ES_BLOCK, es_plan()))}


def write(directory):
    """Create the four frozen files in a new directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    files = _files(directory)
    for path, waves in files.values():
        with path.open("xb") as f:
            f.write(_plan_bytes(waves))
    record = freeze_record(files)
    with (directory / "ls02-freeze.json").open("x", encoding="utf-8") as f:
        f.write(json.dumps(record, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    return record


def check(directory):
    """Regenerate the plans and compare them byte for byte with a frozen directory."""
    directory = Path(directory)
    problems = []
    frozen = json.loads((directory / "ls02-freeze.json").read_text(encoding="utf-8"))
    files = _files(directory)
    for path, waves in files.values():
        if path.read_bytes() != _plan_bytes(waves):
            problems.append(f"{path.name} differs from the generator")
    for key, value in freeze_record(files).items():
        if canonical(frozen.get(key)) != canonical(value):
            problems.append(f"frozen {key} differs")
    return problems


_MOVED = {"ByteCodec", "parity", "render", "roles", "classify", "collect", "analyze", "summarize_cell", "tail"}


def __getattr__(name):
    # Kept importable for callers of the first LS-02 draft. See docs/longserve-diagnostics.md.
    if name in _MOVED:
        from . import ls02_analysis
        return getattr(ls02_analysis, name)
    raise AttributeError(name)


def main(argv=None):
    argv = list(argv) if argv is not None else None
    import sys
    args_in = sys.argv[1:] if argv is None else argv
    if args_in and args_in[0] in ("render", "drift", "cache-gate", "tail", "analyze"):
        from . import ls02_analysis
        return ls02_analysis.main(args_in)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="write the frozen plans to a new directory").add_argument("--out", type=Path, required=True)
    sub.add_parser("check", help="compare a frozen directory with the generator").add_argument("directory", type=Path)
    for name in ("render", "drift", "cache-gate", "tail", "analyze"):
        sub.add_parser(name, help="see python -m benchmancer.ls02_analysis " + name)
    args = parser.parse_args(args_in)
    if args.cmd == "plan":
        record = write(args.out)
        print(canonical({k: dict(sha256=v["sha256"], waves=v["waves"]) for k, v in record["plans"].items()}))
    else:
        problems = check(args.directory)
        if problems:
            parser.exit(1, "\n".join(problems) + "\n")
        print("frozen plan matches the generator")


if __name__ == "__main__":
    main()
