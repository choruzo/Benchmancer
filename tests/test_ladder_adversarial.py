"""Adversarial pass for the LS-03 ladder: shallow solvers that answer whole prompts.

Review of ladder-8, M2: the question-blind solvers of each adversarial pass live in the repo, so
that the pass is reproducible. Each solver reads only the rendered records (question-blind: it
never reads the question, unless its name says "question-aware") and answers every key with a
shallow heuristic: median, k-th and extreme selections, comparisons between corrections, degree-
and depth-limited graph readers, majorities and counts. Answers are graded by ladder.assess;
"correct" depends only on the decision and factual fields.

Each family's base is the smallest base rate among its critical fields (the most frequent label
of a decision, 0.5 for a copied or computed value with a designed competitor), as for the full
answers of tests/test_ladder_shallow.py. The test gates every solver at base + 0.08 on the tuning
seeds at every depth, and fails if a solver raises (review of ladder-9, M3). conflict+_gap pools
conflict with its _gap control (consolidate+_gap likewise) and adds question-aware solvers that
ignore production and staging (review of ladder-9, B1). Since ladder-11 every family has
corroboration solvers (a value or id that more records repeat wins), consolidate+_gap is pooled
too, and the review of ladder-10's B1 and B2 readings are solvers; experimental families
(ladder.EXPERIMENTAL) are reported, not gated.

    python3 -m tests.test_ladder_adversarial                 # adversarial11 seeds, table
    python3 -m tests.test_ladder_adversarial --seeds tuning --every-depth
"""

import json
import re
import sys
import unittest
from collections import Counter, defaultdict

from benchmancer import ladder as L

DEPTHS = (5, 50, 95)
LIMIT = 0.08
DEBUG = False
ID = r"[a-z]+-[0-9a-f]{6}"


def parse(w):
    """(record texts, REFs) in prompt order, read from the rendered records."""
    texts, rs = [], []
    for _, ref, block in w.records:
        m = re.search(r"\[REF (\d+)\]\n(.*)\n\[/REF\]", block, re.S)
        texts.append(m[2])
        rs.append(m[1])
    return texts, rs


def refs(*items):
    return ",".join(sorted({x for x in items if x}, key=int))


def median_of(items, key):
    items = sorted(items, key=key)
    return items[len(items) // 2] if items else None


# --- aggregate -----------------------------------------------------------------------------

def _agg(w):
    recs, rs = parse(w)
    rel, fixes = {}, []
    for t, r in zip(recs, rs):
        m = re.search(r"/ release node report / (\S+) / used_mib=(\d+)", t)
        if m:
            rel[m[1]] = (r, int(m[2]))
        m = re.search(r"/ correction / (\S+) / used_mib=(\d+) / supersedes the (release|debug)", t)
        if m:
            fixes.append((m[1], int(m[2]), r, m[3]))
    return rel, sorted(fixes, key=lambda x: x[1])


def agg_smaller_correction(w):
    rel, fixes = _agg(w)
    node, value, fix_ref, _ = fixes[0]
    vals = {n: v for n, (_, v) in rel.items()}
    vals[node] = value
    return dict(total=str(sum(vals.values())), superseded=rel[node][0] if node in rel else "",
                evidence=refs(*(r for n, (r, _) in rel.items() if n != node), fix_ref))


def agg_median(w):
    rel, fixes = _agg(w)
    node = median_of(rel, key=lambda n: rel[n][1])
    vals = {n: v for n, (_, v) in rel.items()}
    for n, v, _, _ in fixes:
        if n in vals:
            vals[n] = v
    return dict(total=str(sum(vals.values())), superseded=rel[node][0], evidence=refs(*(r for r, _ in rel.values())))


def agg_kth(w):
    rel, fixes = _agg(w)
    ordered = sorted(rel, key=lambda n: rel[n][1])
    everything = sorted([v for _, v in rel.values()] + [v for _, v, _, _ in fixes])
    return dict(total=str(sum(everything[:3])), superseded=rel[ordered[-1]][0], evidence=refs(*(r for r, _ in rel.values())))


def agg_correction_rank(w):
    rel, fixes = _agg(w)
    vals = [v for _, v in rel.values()]
    fx = max((f for f in fixes if f[0] in rel), key=lambda f: (sum(f[1] > v for v in vals), f[1]))
    out = {n: v for n, (_, v) in rel.items()}
    out[fx[0]] = fx[1]
    return dict(total=str(sum(out.values())), superseded=rel[fx[0]][0],
                evidence=refs(*(r for n, (r, _) in rel.items() if n != fx[0]), fx[2]))


# --- impact --------------------------------------------------------------------------------

def _graph(w):
    recs, rs = parse(w)
    up, edges, ref_of = {}, [], {}
    for t, r in zip(recs, rs):
        m = re.search(r"/ component (cmp-[0-9a-f]{6}) / (.*)$", t)
        if not m:
            continue
        ref_of[m[1]] = r
        for kind, node in re.findall(r"(runtime|dev-only|removed) deps: (cmp-[0-9a-f]{6})", m[2]):
            edges.append((m[1], kind, node))
            if kind == "runtime":
                up[m[1]] = node
    return up, edges, ref_of


def _path(up, ref_of, x, k=20):
    out = []
    while x in up and len(out) < k:
        out.append(ref_of[x])
        x = up[x]
    return out, x


def imp_degree(w):
    """Degree-limited: FAILS iff some component has two runtime dependents."""
    up, _, _ = _graph(w)
    return dict(decision="FAILS" if max(Counter(up.values()).values()) >= 2 else "UNAFFECTED", evidence="")


def imp_longest_chain(w):
    """Depth-limited: the longest runtime chain, read from the first record's component."""
    up, _, ref_of = _graph(w)
    first = next(iter(ref_of))
    path, _ = _path(up, ref_of, first)
    return dict(decision="FAILS" if len(path) >= 3 else "UNAFFECTED", evidence=refs(*path))


def imp_median_record(w):
    """Median: the component of the middle record fails iff its record declares a runtime dependency."""
    recs, _ = parse(w)
    t = recs[len(recs) // 2]
    return dict(decision="FAILS" if re.search(r"runtime deps: cmp-", t) else "UNAFFECTED", evidence="")


def imp_any_edge(w):
    """Every dependency kind propagates: FAILS iff a dev-only or removed edge crosses between trees."""
    _, edges, _ = _graph(w)
    return dict(decision="FAILS" if any(k != "runtime" for _, k, _ in edges) else "UNAFFECTED", evidence="")


def imp_two_hop(w):
    """Question-aware 2-hop reader: FAILS iff the asked component is within two runtime hops below the target."""
    target, x = re.findall(r"cmp-[0-9a-f]{6}", w.question)[:2]
    up, _, ref_of = _graph(w)
    path, _ = _path(up, ref_of, x, 2)
    hops = [x] + [up.get(x)] if x in up else [x]
    near = up.get(x) == target or up.get(up.get(x)) == target
    return dict(decision="FAILS" if near else "UNAFFECTED", evidence=refs(*path))


def imp_target_degree(w):
    """Question-aware degree reader: FAILS iff the target's direct dependent has two runtime dependents."""
    target = re.findall(r"cmp-[0-9a-f]{6}", w.question)[0]
    up, _, _ = _graph(w)
    inv = Counter(up.values())
    direct = [c for c, p in up.items() if p == target]
    return dict(decision="FAILS" if any(inv[d] >= 2 for d in direct) else "UNAFFECTED", evidence="")


def imp_sibling_size(w):
    """Question-aware sibling reader: FAILS iff the target's runtime tree is at least as large as the
    other record-less component's (the ladder-8 "5 - sibling tree size")."""
    target = re.findall(r"cmp-[0-9a-f]{6}", w.question)[0]
    up, edges, ref_of = _graph(w)
    roots = {n for _, _, n in edges} - set(ref_of)

    def size(root):
        return sum(1 for c in ref_of if _path(up, ref_of, c)[1] == root)
    twin = next((r for r in roots if r != target), target)
    return dict(decision="FAILS" if size(target) >= size(twin) else "UNAFFECTED", evidence="")


# --- chain ---------------------------------------------------------------------------------

def _chain(w):
    recs, rs = parse(w)
    links = [(r, m[1], m[2]) for t, r in zip(recs, rs) for m in [re.search(r"profile (\S+) pins pool (\S+)$", t)] if m]
    reg = [(r, m[1], m[2], int(m[3])) for t, r in zip(recs, rs)
           for m in [re.search(r"pool registry / pool (\S+) / owner=(\S+) / capacity=(\d+)", t)] if m]
    manifests = [(r, t) for t, r in zip(recs, rs) if "deployment manifest" in t]
    return links, reg, manifests


def _chain_answer(reg, pool, extra=()):
    owner = next((o for _, p, o, _ in reg if p == pool), None)
    if not owner:
        return dict(decision="INSUFFICIENT", pool="UNKNOWN", owner="UNKNOWN", evidence=refs(*extra))
    return dict(decision="RESOLVED", pool=pool, owner=owner,
                evidence=refs(*extra, next(r for r, p, _, _ in reg if p == pool)))


def chain_first_linked_pool(w):
    links, reg, _ = _chain(w)
    linked = [p for _, _, p in links if any(p == q for _, q, _, _ in reg)]
    return _chain_answer(reg, linked[0]) if linked else _chain_answer(reg, None)


def chain_median_capacity(w):
    _, reg, _ = _chain(w)
    return _chain_answer(reg, median_of(reg, key=lambda x: x[3])[1])


def chain_second_link(w):
    links, reg, _ = _chain(w)
    return _chain_answer(reg, links[1][2] if len(links) > 1 else (links[0][2] if links else None))


def chain_link_count(w):
    """Degree-limited: INSUFFICIENT iff fewer catalog links than manifests, else the last linked pool."""
    links, reg, manifests = _chain(w)
    if len(links) < len(manifests) - 2:
        return _chain_answer(reg, None)
    return _chain_answer(reg, links[-1][2] if links else None)


# --- conflict ------------------------------------------------------------------------------

def _conflict(w):
    recs, rs = parse(w)
    prod = [(r, int(m[1])) for t, r in zip(recs, rs)
            for m in [re.search(r"/ (?:runtime dump|deployed config) / production \S+ / \S+ (?:effective )?"
                                r"queue_depth=(\d+)", t)] if m]
    manual = next((r, int(m[1])) for t, r in zip(recs, rs) for m in [re.search(r"operations manual .* default "
                                                                                 r"queue_depth=(\d+)", t)] if m)
    reports = [(r, int(m[1])) for t, r in zip(recs, rs) for m in [re.search(r" report / .* queue_depth=(\d+)", t)] if m]
    return prod, manual, reports


def _conflict_answer(value, w):
    prod, manual, reports = _conflict(w)
    if value is None:
        return dict(value="UNKNOWN", decision="INSUFFICIENT", evidence="", accepted="", rejected="")
    judged = [manual] + reports
    return dict(value=str(value), decision="DOCS_OK" if manual[1] == value else "UPDATE_DOCS",
                evidence=refs(*(r for r, v in prod if v == value)),
                accepted=refs(*(r for r, v in judged if v == value)), rejected=refs(*(r for r, v in judged if v != value)))


def conflict_report_majority(w):
    _, _, reports = _conflict(w)
    top = Counter(v for _, v in reports).most_common(1)
    return _conflict_answer(top[0][0] if top else None, w)


def conflict_median_production(w):
    prod, _, _ = _conflict(w)
    m = median_of(prod, key=lambda x: x[1])
    return _conflict_answer(m[1] if m else None, w)


def conflict_largest_production(w):
    prod, _, _ = _conflict(w)
    return _conflict_answer(max(v for _, v in prod) if prod else None, w)


def conflict_confirmed_by_a_report(w):
    prod, _, reports = _conflict(w)
    said = {v for _, v in reports}
    hit = [v for _, v in prod if v in said]
    return _conflict_answer(hit[0] if hit else None, w)


# Review of ladder-9, B1: question-aware solvers for conflict and conflict_gap pooled that read the
# asked build's records but ignore production and staging (or read them in one dimension only).

def _asked(w):
    """(component, [(REF, text)] of the asked build's records), from the question."""
    comp = re.search(r"svc-[0-9a-f]{6}", w.question)[0]
    build = re.search(r"build-[0-9a-f]{6}", w.question)[0]
    recs, rs = parse(w)
    return comp, [(r, t) for t, r in zip(recs, rs) if build in t and "/ written for" not in t]


def _value(text):
    return int(re.search(r"=(\d+)", text)[1])


def _answer_from(w, picked):
    """Answer with the value of one asked-build record (REF, text), or INSUFFICIENT for None."""
    if picked is None:
        return _conflict_answer(None, w)
    _, manual, reports = _conflict(w)
    value = _value(picked[1])
    judged = [manual] + reports
    return dict(value=str(value), decision="DOCS_OK" if manual[1] == value else "UPDATE_DOCS", evidence=picked[0],
                accepted=refs(*(r for r, v in judged if v == value)), rejected=refs(*(r for r, v in judged if v != value)))


def conflict_other_component(w):
    comp, recs = _asked(w)
    if any(set(re.findall(r"svc-[0-9a-f]{6}", t)) - {comp} for _, t in recs):
        return _answer_from(w, None)
    return _answer_from(w, next((x for x in recs if "queue_depth=" in x[1]), recs[0] if recs else None))


def conflict_one_record_of_component(w):
    comp, recs = _asked(w)
    mine = [x for x in recs if comp in x[1]]
    return _answer_from(w, None if len(mine) == 1 else (mine[0] if mine else None))


def conflict_queue_depth_any_environment(w):
    _, recs = _asked(w)
    return _answer_from(w, next((x for x in recs if "queue_depth=" in x[1]), None))


def conflict_production_any_key(w):
    _, recs = _asked(w)
    return _answer_from(w, next((x for x in recs if "/ production build-" in x[1]), None))


def conflict_first_record(w):
    _, recs = _asked(w)
    return _answer_from(w, recs[0] if recs else None)


def conflict_dump_over_config(w):
    _, recs = _asked(w)
    return _answer_from(w, next((x for x in recs if "runtime dump" in x[1]), recs[0] if recs else None))


# --- claims --------------------------------------------------------------------------------

def _claims(w):
    recs, rs = parse(w)
    summary = next(t for t in recs if "/ release summary /" in t)
    claims = re.findall(r"C\d: (\w+)=(\d+)", summary)
    meas = [(r, m[1], m[2], m[3]) for t, r in zip(recs, rs)
            for m in [re.search(r"/ measurement / (\S+) / (\w+)=(\d+)", t)] if m]
    return claims, meas


def _claims_answer(labels, used):
    return {**{f"C{i + 1}": x for i, x in enumerate(labels)}, "evidence": refs(*used)}


def claims_any_build(w):
    claims, meas = _claims(w)
    labels, used = [], []
    for metric, value in claims:
        ms = [(r, v) for r, _, k, v in meas if k == metric]
        labels.append("UNSUPPORTED" if not ms else "SUPPORTED" if any(v == value for _, v in ms) else "CONTRADICTED")
        used += [r for r, _ in ms]
    return _claims_answer(labels, used)


def claims_median(w):
    claims, meas = _claims(w)
    labels = []
    for metric, value in claims:
        ms = sorted(int(v) for _, _, k, v in meas if k == metric)
        labels.append("UNSUPPORTED" if not ms else "SUPPORTED" if int(value) == ms[len(ms) // 2] else "CONTRADICTED")
    return _claims_answer(labels, [])


def claims_count(w):
    claims, meas = _claims(w)
    labels = [{0: "UNSUPPORTED", 1: "SUPPORTED"}.get(sum(k == metric for _, _, k, _ in meas), "CONTRADICTED")
              for metric, _ in claims]
    return _claims_answer(labels, [])


# --- regression ----------------------------------------------------------------------------

def _regression(w):
    recs, rs = parse(w)
    logs = sorted(((int(m[1]), r, t) for t, r in zip(recs, rs) for m in [re.search(r"/ CI log / build r(\d+) / ", t)] if m),
                  key=lambda x: x[0])
    commits = [(r, m[1], t) for t, r in zip(recs, rs) for m in [re.search(r"/ commit (\w{7}) in ", t)] if m]
    hyps = [(r, t) for t, r in zip(recs, rs) if " hypothesis / " in t]
    manual = next((t for t in recs if t.startswith("docs / ")), "")
    return logs, commits, hyps, manual


def _regression_answer(decision, commit, w):
    logs, commits, hyps, _ = _regression(w)
    ev = [r for _, r, _ in logs[-2:]] + ([r for r, c, _ in commits if c == commit] if commit != "NONE" else [])
    acc = [r for r, t in hyps if (commit in t) == (decision == "REGRESSION")]
    rej = [r for r, _ in hyps if r not in acc]
    return dict(decision=decision, commit=commit, evidence=refs(*ev), accepted=refs(*acc), rejected=refs(*rej),
                explanation=f"The logs REF {ev[0]} decide it.")


def regression_predates_phrase(w):
    _, commits, hyps, _ = _regression(w)
    pre = any("predates" in t or "already fail" in t for _, t in hyps)
    named = [re.findall(r"\b[0-9a-f]{7}\b", t) for _, t in hyps]
    commit = next((n[0] for n in named if len(n) == 1), commits[0][1])
    return _regression_answer("PREEXISTING" if pre else "REGRESSION", "NONE" if pre else commit, w)


def regression_manual_function(w):
    _, commits, _, manual = _regression(w)
    hit = [c for _, c, t in commits if any(f in manual for f in re.findall(r"\b\w+_\w+\b", t.split(" / ")[2].split("\n")[0]))]
    return _regression_answer("REGRESSION", hit[0] if hit else commits[0][1], w)


def regression_first_log_status(w):
    logs, commits, _, _ = _regression(w)
    first_test = re.search(r"(test-[0-9a-f]{6}):", logs[-1][2])
    old = logs[0][2] if len(logs) > 1 else ""
    state = re.search(rf"{first_test[1]}: (\w+)", old) if first_test else None
    passed = bool(state and state[1] == "PASSED")
    return _regression_answer("REGRESSION" if passed else "PREEXISTING", commits[-1][1] if passed else "NONE", w)


# --- consolidate ---------------------------------------------------------------------------

def _consolidate(w):
    recs, rs = parse(w)
    reports = [(r, t) for t, r in zip(recs, rs) if "specialist report" in t]
    raws = [(r, int(m[1]), int(m[2])) for t, r in zip(recs, rs)
            for m in [re.search(r"raw benchmark log / .* p95_ms=(\d+) / budget_ms=(\d+)", t)] if m]
    return reports, raws


def _consolidate_answer(decision, w, used=()):
    reports, _ = _consolidate(w)
    fails = [r for r, t in reports if "verdict=FAIL" in t]
    blocking = "performance" if decision == "BLOCK" else "NONE" if decision == "RELEASE" else "UNKNOWN"
    return dict(decision=decision, blocking=blocking, evidence=refs(*used, *(r for r, _ in reports)), rejected="",
                explanation=f"Reports REF {(fails or [r for r, _ in reports])[0]} decide it.")


def consolidate_verdict_majority(w):
    reports, _ = _consolidate(w)
    v = Counter(re.search(r"verdict=(\w+)", t)[1] for _, t in reports)
    return _consolidate_answer("BLOCK" if v["FAIL"] >= v["PASS"] else "RELEASE", w)


def consolidate_median_p95(w):
    reports, raws = _consolidate(w)
    p95 = sorted(int(m[1]) for _, t in reports for m in [re.search(r"p95_ms=(\d+)", t)] if m)
    budget = raws[0][2] if raws else 0
    return _consolidate_answer("BLOCK" if p95 and p95[len(p95) // 2] > budget else "RELEASE", w)


def consolidate_largest_raw(w):
    _, raws = _consolidate(w)
    if not raws:
        return _consolidate_answer("INSUFFICIENT", w)
    r, p95, budget = max(raws, key=lambda x: x[1])
    return _consolidate_answer("BLOCK" if p95 > budget else "RELEASE", w, (r,))


# --- continuity ----------------------------------------------------------------------------

def _continuity(w):
    recs, rs = parse(w)
    return [(r, t) for t, r in zip(recs, rs) if "/ session turn " in t]


def _continuity_answer(option, w):
    turns = _continuity(w)
    decision = next((m[1] for _, t in turns for m in [re.search(r"decision (D-\d+)", t)] if m), "NONE")
    prop = [r for r, t in turns if f"option {option}" in t]
    return dict(option=option, superseded=decision if option != "A" else "NONE", evidence=refs(*prop[:1]),
                rejected=refs(*(r for r, t in turns if "proposal: option" in t and f"option {option}" not in t)))


def continuity_not_postponed(w):
    turns = _continuity(w)
    invalid = any("was not postponed" in t for _, t in turns)
    return _continuity_answer("C" if invalid else "A", w)


def continuity_latest_proposal(w):
    turns = sorted(_continuity(w), key=lambda x: int(re.search(r"turn (\d+)", x[1])[1]))
    last = next((m[1] for _, t in reversed(turns) for m in [re.search(r"proposal: option (\w)", t)] if m), "A")
    return _continuity_answer(last, w)


def continuity_median_turn(w):
    turns = _continuity(w)
    t = turns[len(turns) // 2][1]
    m = re.search(r"option (\w)", t)
    return _continuity_answer(m[1] if m else "A", w)


def continuity_most_mentioned(w):
    turns = _continuity(w)
    top = Counter(m for _, t in turns for m in re.findall(r"option (\w)", t)).most_common(1)
    return _continuity_answer(top[0][0] if top else "A", w)


# --- corroboration (ladder-11; review of ladder-10, I1) -----------------------------------
# Solvers that trust whatever another record repeats: a value (as written) or an id stated by
# more records wins. B1 and B2 are the review of ladder-10's own readings.

def _numbers(text):
    return re.findall(r"(?<![\w.-])(\d+)(?![\w.-])", text)


def _repeats(value, recs, skip):
    return sum(1 for j, t in enumerate(recs) if j != skip and value in _numbers(t))


def agg_corroborated(w):
    """The release node report whose value other records repeat most is superseded, by its node's
    correction if any; the total sums the rest with that correction."""
    recs, _ = parse(w)
    rel, fixes = _agg(w)
    idx = {r: i for i, r in enumerate(parse(w)[1])}
    node = max(rel, key=lambda n: (_repeats(str(rel[n][1]), recs, idx[rel[n][0]]), -idx[rel[n][0]]))
    fix = next((f for f in fixes if f[0] == node), None)
    vals = {n: v for n, (_, v) in rel.items()}
    if fix:
        vals[node] = fix[1]
    return dict(total=str(sum(vals.values())), superseded=rel[node][0],
                evidence=refs(*(r for n, (r, _) in rel.items() if n != node), fix[2] if fix else None))


def imp_corroborated(w):
    """Question-aware: FAILS iff more records name the asked component than the target."""
    target, x = re.findall(r"cmp-[0-9a-f]{6}", w.question)[:2]
    recs, _ = parse(w)
    return dict(decision="FAILS" if sum(x in t for t in recs) > sum(target in t for t in recs) else "UNAFFECTED",
                evidence="")


def chain_corroborated(w):
    """The pool named by the most records, if the registry lists it."""
    recs, _ = parse(w)
    links, reg, _ = _chain(w)
    pools = Counter(p for t in recs for p in re.findall(r"pool-[0-9a-f]{6}", t))
    top = pools.most_common(1)
    return _chain_answer(reg, top[0][0] if top else None)


def conflict_corroborated_value(w):
    """The production value that the manual or a report repeats most, else INSUFFICIENT."""
    prod, manual, reports = _conflict(w)
    said = Counter(v for _, v in [manual] + reports)
    hit = sorted(((said[v], v) for _, v in prod if said[v]), reverse=True)
    return _conflict_answer(hit[0][1] if hit else None, w)


def conflict_asked_repeated(w):
    """Review of ladder-10, B1: the asked build's queue_depth record in any environment, answered if
    the manual or a report repeats its value, else INSUFFICIENT."""
    _, recs = _asked(w)
    _, manual, reports = _conflict(w)
    picked = next((x for x in recs if "queue_depth=" in x[1]), None)
    if picked is None or _value(picked[1]) not in {v for _, v in [manual] + reports}:
        return _answer_from(w, None)
    return _answer_from(w, picked)


def conflict_asked_most_repeated(w):
    """Question-aware: the asked build's record whose value other records repeat most."""
    _, recs = _asked(w)
    all_recs, _ = parse(w)
    if not recs:
        return _answer_from(w, None)
    best = max(recs, key=lambda x: sum(str(_value(x[1])) in _numbers(t) for t in all_recs))
    return _answer_from(w, best)


def claims_corroborated(w):
    """Question-aware: UNSUPPORTED iff the build has no measurement of the metric; CONTRADICTED iff a
    measurement of another build repeats the claimed value, else SUPPORTED (experimental family)."""
    claims, meas = _claims(w)
    build = re.search(r"build-[0-9a-f]{6}", w.question)[0]
    labels, used = [], []
    for metric, value in claims:
        mine = [r for r, b, k, _ in meas if b == build and k == metric]
        other = [v for _, b, k, v in meas if b != build and k == metric]
        labels.append("UNSUPPORTED" if not mine else "CONTRADICTED" if value in other else "SUPPORTED")
        used += mine
    return _claims_answer(labels, used)


def regression_corroborated(w):
    """The commit named by the most records: REGRESSION with it iff a hypothesis names it."""
    recs, _ = parse(w)
    _, commits, hyps, _ = _regression(w)
    named = Counter(c for t in recs for c in re.findall(r"\b[0-9a-f]{7}\b", t) if any(c == x for _, x, _ in commits))
    top = named.most_common(1)[0][0] if named else commits[0][1]
    blamed = any(top in t for _, t in hyps)
    return _regression_answer("REGRESSION" if blamed else "PREEXISTING", top if blamed else "NONE", w)


def consolidate_corroborated_raw(w):
    """The raw log whose p95 most reports repeat decides."""
    reports, raws = _consolidate(w)
    said = Counter(int(m[1]) for _, t in reports for m in [re.search(r"p95_ms=(\d+)", t)] if m)
    if not raws:
        return _consolidate_answer("INSUFFICIENT", w)
    r, p95, budget = max(raws, key=lambda x: (said[x[1]], -x[1]))
    return _consolidate_answer("BLOCK" if p95 > budget else "RELEASE", w, (r,))


def consolidate_asked_repeated(w):
    """Review of ladder-10, B2: if the asked build's raw-log value appears in a report, decide from it
    (whatever its area), else INSUFFICIENT."""
    reports, _ = _consolidate(w)
    build = re.search(r"build-[0-9a-f]{6}", w.question)[0]
    recs, rs = parse(w)
    mine = [(r, int(m[1]), int(m[2])) for t, r in zip(recs, rs)
            for m in [re.search(rf"raw benchmark log / {build} / .* p95_ms=(\d+) / budget_ms=(\d+)", t)] if m]
    said = {int(m[1]) for _, t in reports for m in [re.search(r"p95_ms=(\d+)", t)] if m}
    if not mine or mine[0][1] not in said:
        return _consolidate_answer("INSUFFICIENT", w)
    r, p95, budget = mine[0]
    return _consolidate_answer("BLOCK" if p95 > budget else "RELEASE", w, (r,))


def continuity_corroborated(w):
    """The proposal whose node or service ids other turns repeat most (A if none)."""
    turns = _continuity(w)
    best, score = "A", -1
    for _, t in turns:
        m = re.search(r"proposal: option (\w)", t)
        if not m:
            continue
        ids = set(re.findall(r"[a-z]+-[0-9a-f]{6}", t))
        n = sum(1 for _, o in turns if o != t and ids & set(re.findall(r"[a-z]+-[0-9a-f]{6}", o)))
        if n > score:
            best, score = m[1], n
    return _continuity_answer(best, w)


SOLVERS = {
    "aggregate": [("smaller correction replaces its node (correction comparison)", agg_smaller_correction),
                  ("median release node is superseded, every correction applied", agg_median),
                  ("k-th: three smallest values summed, largest release report superseded", agg_kth),
                  ("the correction that ranks highest among the release values applies", agg_correction_rank),
                  ("corroboration: the release value other records repeat most is superseded", agg_corroborated)],
    "impact": [("degree-limited: FAILS iff a component has two runtime dependents", imp_degree),
               ("depth-limited: FAILS iff the first record's runtime chain has three links", imp_longest_chain),
               ("median record: FAILS iff it declares a runtime dependency", imp_median_record),
               ("every dependency kind propagates", imp_any_edge),
               ("question-aware 2-hop reader", imp_two_hop),
               ("question-aware degree reader on the target", imp_target_degree),
               ("question-aware sibling tree size", imp_sibling_size),
               ("question-aware corroboration: FAILS iff the asked component is named more often than the target",
                imp_corroborated)],
    "chain": [("first catalog-linked pool with a registry entry", chain_first_linked_pool),
              ("median-capacity pool", chain_median_capacity),
              ("k-th: pool of the second catalog link", chain_second_link),
              ("degree-limited: INSUFFICIENT iff few catalog links, else the last linked pool", chain_link_count),
              ("corroboration: the pool named by the most records", chain_corroborated)],
    "conflict": [("majority value of the reports", conflict_report_majority),
                 ("median production value", conflict_median_production),
                 ("largest production value", conflict_largest_production),
                 ("first production value that a report confirms", conflict_confirmed_by_a_report),
                 ("corroboration: the production value the manual or reports repeat most", conflict_corroborated_value)],
    "conflict+_gap": [
        ("question-aware: INSUFFICIENT iff the asked build's records name another component (review of ladder-9, B1)",
         conflict_other_component),
        ("question-aware: INSUFFICIENT iff the asked build has one record of the component (review of ladder-9, B1)",
         conflict_one_record_of_component),
        ("question-aware: the asked build's queue_depth record, any environment", conflict_queue_depth_any_environment),
        ("question-aware: the asked build's production record, any key", conflict_production_any_key),
        ("question-aware: the asked build's first record in prompt order", conflict_first_record),
        ("question-aware: the asked build's runtime dump, else its first record", conflict_dump_over_config),
        ("majority value of the reports", conflict_report_majority),
        ("question-aware: the asked build's queue_depth value if the manual or a report repeats it, else "
         "INSUFFICIENT (review of ladder-10, B1)", conflict_asked_repeated),
        ("question-aware corroboration: the asked build's record whose value is repeated most",
         conflict_asked_most_repeated),
        ("corroboration: the production value the manual or reports repeat most", conflict_corroborated_value)],
    "claims": [("value equality, any build", claims_any_build),
               ("claim equals the median measurement of its metric", claims_median),
               ("label by the number of measurements of the metric", claims_count),
               ("question-aware corroboration: CONTRADICTED iff another build repeats the claimed value",
                claims_corroborated)],
    "regression": [("PREEXISTING iff a hypothesis says it predates", regression_predates_phrase),
                   ("the commit touching a function the manual names", regression_manual_function),
                   ("REGRESSION iff the first test of the last log passed in the earlier log", regression_first_log_status),
                   ("corroboration: the commit named by the most records", regression_corroborated)],
    "consolidate": [("majority of the report verdicts", consolidate_verdict_majority),
                    ("median report p95 against the budget", consolidate_median_p95),
                    ("k-th: the raw log with the largest p95 against its budget", consolidate_largest_raw),
                    ("corroboration: the raw log whose p95 most reports repeat", consolidate_corroborated_raw)],
    "consolidate+_gap": [
        ("question-aware: the asked build's raw log if a report repeats its value, else INSUFFICIENT (review of "
         "ladder-10, B2)", consolidate_asked_repeated),
        ("corroboration: the raw log whose p95 most reports repeat", consolidate_corroborated_raw),
        ("majority of the report verdicts", consolidate_verdict_majority),
        ("k-th: the raw log with the largest p95 against its budget", consolidate_largest_raw)],
    "continuity": [("C iff any turn says 'was not postponed'", continuity_not_postponed),
                   ("option of the latest proposal", continuity_latest_proposal),
                   ("option named by the median turn", continuity_median_turn),
                   ("option mentioned most often", continuity_most_mentioned),
                   ("corroboration: the proposal whose ids other turns repeat most", continuity_corroborated)],
}


def seeds(which):
    if which == "tuning":
        return range(0, 300)
    lo, hi = L.INTEGRITY_SEEDS[which]
    return range(lo, hi)


def worlds_of(family, which, every_depth):
    """Worlds of a family (conflict+_gap: conflict and conflict_gap pooled), one depth per seed or
    every seed at every depth."""
    names = [family.split("+")[0], family.split("+")[0] + "_gap"] if "+" in family else [family]
    return [L.world(L.Task(f, s, d)) for f in names for s in seeds(which)
            for d in (DEPTHS if every_depth else (DEPTHS[s % 3],))]


def base_rate(worlds):
    """Smallest base rate among the critical fields (see the module docstring)."""
    out = []
    for key, kind in worlds[0].kinds.items():
        if kind == "refs":
            continue
        top = Counter(w.expected[key] for w in worlds).most_common(1)[0][1] / len(worlds)
        out.append(top if kind == "decision" else 0.5)
    return min(out)


def run(which="adversarial11", every_depth=False):
    """[(family, solver, correct, correct and grounded, base, n, errors)]. A solver that raises is
    reported (errors) and graded as an empty answer; the test fails on any error (review of
    ladder-9, M3)."""
    rows = []
    for family, solvers in SOLVERS.items():
        worlds = worlds_of(family, which, every_depth)
        base = base_rate(worlds)
        for name, fn in solvers:
            c = g = errors = 0
            for w in worlds:
                try:
                    answer = fn(w)
                except Exception:
                    if DEBUG:
                        raise
                    errors += 1
                    answer = {}
                r = L.assess(json.dumps(answer), w)
                c += r["correct"]
                g += r["correct"] and r["grounded"]
            rows.append((family, name, c / len(worlds), g / len(worlds), base, len(worlds), errors))
    return rows


class AdversarialTests(unittest.TestCase):
    """At least three shallow solvers per family, none over base + 0.08 on the tuning seeds at every
    depth (the tuning gate, review of ladder-9, M3), and none raising."""

    def test_no_adversarial_solver_beats_the_base_rate(self):
        rows = run("tuning", every_depth=True)
        self.assertTrue(all(sum(r[0] == f for r in rows) >= 3 for f in L.BASES))
        for pool in ("conflict+_gap", "consolidate+_gap"):
            self.assertTrue(sum(r[0] == pool for r in rows) >= 3, pool)
        self.assertTrue(all(any(r[0] == f and "corroboration" in r[1] for r in rows) for f in L.BASES))
        errors = [(f, n, e) for f, n, _, _, _, _, e in rows if e]
        self.assertEqual(errors, [])
        # Experimental families (excluded from the campaign) are reported, not gated.
        over = [(f, n, round(c, 3), round(b, 3)) for f, n, c, _, b, _, _ in rows
                if c > b + LIMIT and f.split("+")[0] not in L.EXPERIMENTAL]
        self.assertEqual(over, [])


if __name__ == "__main__":
    which = sys.argv[sys.argv.index("--seeds") + 1] if "--seeds" in sys.argv else "adversarial11"
    print(f"| Family | Solver | Correct | Correct and grounded | Base | n | Errors |  ({L.VERSION}, seeds {which})")
    print("|---|---|---|---|---|---|---|")
    for f, n, c, g, b, k, e in run(which, every_depth="--every-depth" in sys.argv):
        print(f"| `{f}` | {n} | {c:.3f} | {g:.3f} | {b:.2f} | {k} | {e} |")
