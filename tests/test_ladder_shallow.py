"""Shortcut battery for the LS-03 ladder (benchmark integrity).

Every rule reads only the rendered records and the question, like the reference solver in
test_ladder.py, but skips the reasoning each family is built to need. Three layers:

1. Generic rule families and learned baselines from benchmancer/integrity.py for every answer
   field of every family and control: magnitude/rank, frequency/majority and cross-record
   co-occurrence, position/order, length, lexical n-grams (ids and numbers in shape form, numbers
   also raw), negation scope, source-type presence, record counts, a decision stump, an
   OR-lexicon, logistic regression over every feature, and a logistic candidate ranker. _gap
   controls are also pooled with their positive cases, both for the decision and for
   "control vs positive" classification.
2. Every shortcut that an earlier review reported (ladder-2, -3, -4 and -5 reviews, including the
   reviewer scripts of the ladder-5 review) as a regression rule, rewritten for the current text.
3. Symmetry: for every copied value, each surface feature of the true value has the same
   distribution as that of its designed competitors (decoys of the same record type).

Rules are fitted on the tuning seeds and scored on the reserved seeds (ladder.INTEGRITY_SEEDS),
three depths, English prompts. A rule over base rate + 15 points is a generator bug until
explained; passing is not proof that no shortcut exists.

Since ladder-11 the case features include the corroboration family (integrity.corroboration_features:
how many other records repeat the asked entity's values as written), gated in every family.

    python3 -m tests.test_ladder_shallow --write            # reserved run: report and hashes
    python3 -m tests.test_ladder_shallow --tuning --write   # tuning gate: docs/longserve-ladder-tuning.md
    python3 -m tests.test_ladder_shallow --audit            # best projection/traversal/corroboration stumps

The battery runs its units (one family or _gap pool each) in BENCHMANCER_LADDER_JOBS worker
processes (default: every CPU) and prints one progress line per unit to stderr; the rows do not
depend on the number of jobs.
"""

import os
import re
import sys
import unittest
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from benchmancer import integrity as I
from benchmancer import ladder as L

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs" / "longserve-ladder-integrity.md"
DEPTHS = (5, 50, 95)
# Symmetry limits: |P(true > competitor) - 0.5| and the largest difference of record-type shares,
# pooled over depths and per depth. Each limit is the larger of a floor (0.1 pooled, 0.15 per depth)
# and SYMMETRY_Z standard errors: 0.5 / sqrt(n) for P, 0.5 * sqrt(2) / sqrt(n) for a difference of
# two shares. SYMMETRY_Z = 4 is about a Bonferroni bound over the ~1,500 statistics of a run, so a
# flag means more than chance (ladder-6 used 1.5 / sqrt(n), narrower than one such band; review
# NIT). Symmetry statistics use every seed at every depth (no learning, so three times the data).
SYMMETRY_LIMIT = 0.1
SYMMETRY_DEPTH_LIMIT = 0.15
SYMMETRY_Z = 4.0
# Development gate on the tuning seeds (operator decision for ladder-6): every gated rule within
# base + 0.08, so that the reserved run (limit base + 0.15) is not tuned to its edge.
TUNING_LIMIT = 0.08


def case(w):
    rows = {r["ref"]: r["text"] for r in w.rows}
    return I.Case(records=tuple(rows[ref] for _, ref, _ in w.records), question=w.question,
                  expected=dict(w.expected), kinds=dict(w.kinds), refs=tuple(ref for _, ref, _ in w.records),
                  positions=tuple(p for p, _, _ in w.records), depth=w.task.depth, group=w.task.family,
                  meta=dict(world=w))


def seeds(which):
    if which == "tuning-fit":
        return range(0, 150)
    if which == "tuning-score":
        return range(150, 300)
    lo, hi = L.INTEGRITY_SEEDS[which]
    return range(lo, hi)


@lru_cache(maxsize=None)
def cases(family, which):
    """One depth per seed, except the tuning halves: the tuning gate scores every row at every
    depth (declared in the rubric's integrity_gates before the ladder-10 tuning run; review of
    ladder-9, M1), so no row is re-scored after the fact."""
    if which in ("tuning-fit", "tuning-score"):
        return cases_every_depth(family, which)
    return tuple(case(L.world(L.Task(family, s, DEPTHS[s % 3]))) for s in seeds(which))


@lru_cache(maxsize=None)
def cases_every_depth(family, which):
    """Every seed at every depth: for the symmetry statistics, which learn nothing."""
    return tuple(case(L.world(L.Task(family, s, d))) for s in seeds(which) for d in DEPTHS)


def W(c):
    return c.meta["world"]


def ticket(c):
    return W(c).prefix.split("\n")[0]


def find(c, pattern):
    """[(ref, match)] over the records in prompt order."""
    return [(ref, m) for ref, text in zip(c.refs, c.records) for m in [re.search(pattern, text)] if m]


# --- regression rules: every shortcut an earlier review reported ----------------------------
# Each takes a case and returns True/False (or a fraction, or None when it does not apply).

def _agg(c):
    out = []
    for ref, m in find(c, r"/ (release node report|correction|debug node report) / (node-[0-9a-f]{6}) / "
                          r"used_mib=(\d+)"):
        out.append((int(m[3]), m[2], ref, m[1]))
    return out


def _regression_logs(c):
    t, test = ticket(c), re.search(r"test-[0-9a-f]{6}", c.question)[0]
    logs = [(ref, m) for ref, m in find(c, rf"^{t} / CI log / build r(\d+) / (.*)$")]
    return t, test, sorted(logs, key=lambda x: int(x[1][1]))


def _symptom(line, test):
    m = re.search(rf"{test}: [^/]*?expected '([^']+)'", line)
    return m[1] if m else None


def _p95(c):
    return [(ref, int(m[1])) for ref, m in find(c, r"specialist report / .*p95_ms=(\d+)")]


def _budget(c):
    return int(re.search(r"budget_ms=(\d+)", "\n".join(c.records))[1])


def _decide(p95, c):
    return "RELEASE" if p95 <= _budget(c) else "BLOCK"


def _qd(c):
    return [(int(m[1]), text) for text in c.records for m in [re.search(r"queue_depth=(\d+)", text)] if m]


def _comp(c):
    return re.search(r"svc-[0-9a-f]{6}", c.question)[0]


def _majority(items):
    return Counter(items).most_common(1)[0][0] if items else None


def _claims(c):
    summary = next(t for t in c.records if "/ release summary /" in t)
    return re.findall(r"C\d: (\w+)=(\d+)", summary)


def _count_label(key):
    return lambda cs: Counter(x.expected[key] for x in cs).most_common(1)[0][1] / len(cs)


RULES = defaultdict(list)   # base family -> [(field, name, fn, base(cases) or None for the default)]


def rule(family, field, name, base=None):
    def deco(fn):
        RULES[family].append((field, name, fn, base))
        return fn
    return deco


# aggregate (ladder-5 review B1: decoys were the largest values)
def _n(c):
    """The number of release node reports: the number of values a total sums."""
    return sum(kind == "release node report" for *_, kind in _agg(c))


# ladder-9: max_node is no longer asked (review of ladder-8, B1). Its rules stay as reported rows
# ("max_node (not asked)", never gated), scored against the node with the largest corrected
# value, the reading the ladder-8 question asked for.
NOT_ASKED = "max_node (not asked)"


def _mx(c):
    """The node with the largest corrected release value (the ladder-8 max_node)."""
    vals = {m[1]: int(m[2]) for _, m in find(c, r"/ release node report / (\S+) / used_mib=(\d+)")}
    for _, m in find(c, r"/ correction / (\S+) / used_mib=(\d+) / supersedes the release node report"):
        vals[m[1]] = int(m[2])
    return max(vals, key=vals.get)


@rule("aggregate", "total", "sum of the n smallest used_mib (n release reports)")
def _(c):
    return str(sum(v for v, *_ in sorted(_agg(c))[:_n(c)])) == c.expected["total"]


@rule("aggregate", "total", "sum of the release node reports (correction ignored)")
def _(c):
    return str(sum(v for v, _, _, kind in _agg(c) if kind == "release node report")) == c.expected["total"]


for _k in (1, 2, 3, 4, 5):
    @rule("aggregate", "total", f"sum of all values after dropping the {_k} largest")
    def _(c, k=_k):
        return str(sum(v for v, *_ in sorted(_agg(c))[:-k])) == c.expected["total"]


for _k in (1, 2, 3, 4, 5):
    @rule("aggregate", NOT_ASKED, f"node of the {_k}. smallest value")
    def _(c, k=_k):
        v = sorted(_agg(c))
        return len(v) >= k and v[k - 1][1] == _mx(c)


@rule("aggregate", NOT_ASKED, "node of the largest release value (correction ignored)")
def _(c):
    return max(x for x in _agg(c) if x[3] == "release node report")[1] == _mx(c)


@rule("aggregate", NOT_ASKED, "node of the largest value of any record")
def _(c):
    return max(_agg(c))[1] == _mx(c)


@rule("aggregate", "superseded", "release report with the largest value")
def _(c):
    return max(x for x in _agg(c) if x[3] == "release node report")[2] == c.expected["superseded"]


@rule("aggregate", "superseded", "release report with the smallest value")
def _(c):
    return min(x for x in _agg(c) if x[3] == "release node report")[2] == c.expected["superseded"]


@rule("aggregate", "superseded", "release report of a node that also has a debug report")
def _(c):
    debug = {n for _, n, _, kind in _agg(c) if kind == "debug node report"}
    hits = [r for _, n, r, kind in _agg(c) if kind == "release node report" and n in debug]
    return (c.expected["superseded"] in hits) / len(hits) if hits else None


@rule("aggregate", NOT_ASKED, "node of the n. smallest value (n release reports)")
def _(c):
    return sorted(_agg(c))[_n(c) - 1][1] == _mx(c)


@rule("aggregate", "evidence", "REFs of the n smallest values")
def _(c):
    return L.refs(*[r for _, _, r, _ in sorted(_agg(c))[:_n(c)]]) == c.expected["evidence"]


@rule("aggregate", "all", "every field by dropping the largest values")
def _(c):
    v, n = sorted(_agg(c)), _n(c)
    rel = [x for x in v if x[3] == "release node report"]
    return (str(sum(x[0] for x in v[:n])) == c.expected["total"]
            and max(rel)[2] == c.expected["superseded"] and L.refs(*[x[2] for x in v[:n]]) == c.expected["evidence"])


# regression (ladder-3 review: first in log, FAILED status; ladder-4 review B1: hypothesis
# phrasing; ladder-5 review B2: other ticket's symptom, symptom count, hypothesis slot and REF)
@rule("regression", "decision", "asked test first in its r log", _count_label("decision"))
def _(c):
    _, test, logs = _regression_logs(c)
    first = re.search(r"(test-[0-9a-f]{6}):", logs[0][1][2])[1]
    return ("REGRESSION" if first == test else "PREEXISTING") == c.expected["decision"]


@rule("regression", "decision", "r+1 status of the asked test starts with FAILED", _count_label("decision"))
def _(c):
    _, test, logs = _regression_logs(c)
    state = re.search(rf"{test}: (.*?)(?: / test-|$)", logs[-1][1][2])[1]
    return ("REGRESSION" if state.startswith("FAILED") else "PREEXISTING") == c.expected["decision"]


@rule("regression", "decision", "REGRESSION iff the asked test's r+1 symptom is the other ticket's",
      _count_label("decision"))
def _(c):
    t, test, logs = _regression_logs(c)
    other = [x for x in c.records if "/ CI log /" in x and not x.startswith(t)]
    if not other:
        return None
    sym = re.search(r"expected '([^']+)'", other[0])[1]
    return ("REGRESSION" if _symptom(logs[-1][1][2], test) == sym else "PREEXISTING") == c.expected["decision"]


@rule("regression", "decision", "PREEXISTING iff the asked test's symptom appears twice in the ticket's logs",
      _count_label("decision"))
def _(c):
    _, test, logs = _regression_logs(c)
    counts = Counter(re.findall(r"expected '([^']+)'", " ".join(m[2] for _, m in logs)))
    mine = _symptom(logs[-1][1][2], test)
    return ("PREEXISTING" if counts[mine] >= 2 else "REGRESSION") == c.expected["decision"]


@rule("regression", "decision", "PREEXISTING iff a hypothesis says 'already fail'", _count_label("decision"))
def _(c):
    said = any("already fail" in x for x in c.records if " hypothesis / " in x)
    return ("PREEXISTING" if said else "REGRESSION") == c.expected["decision"]


@rule("regression", "accepted", "the hypothesis nearer the start")
def _(c):
    return [r for r, x in zip(c.refs, c.records) if " hypothesis / " in x][0] == c.expected["accepted"]


@rule("regression", "accepted", "the hypothesis with the larger REF")
def _(c):
    return str(max(int(r) for r, x in zip(c.refs, c.records) if " hypothesis / " in x)) == c.expected["accepted"]


@rule("regression", "commit", "the commit named by a hypothesis that names one commit")
def _(c):
    named = [re.findall(r"\b[0-9a-f]{7}\b", x) for x in c.records if " hypothesis / " in x]
    one = [n[0] for n in named if len(n) == 1]
    return (one[0] if one else "NONE") == c.expected["commit"]


# consolidate (ladder-5 review I1: majority of p95 values, p95 seen twice, _gap phrase; attack2:
# nearest report, largest REF)
@rule("consolidate", "decision", "majority p95 value against the budget", _count_label("decision"))
def _(c):
    vals = [int(v) for x in c.records for v in re.findall(r"p95_ms=(\d+)", x)]
    top = Counter(vals).most_common()
    pred = "INSUFFICIENT" if len(top) > 1 and top[0][1] == top[1][1] else _decide(top[0][0], c)
    return pred == c.expected["decision"]


@rule("consolidate", "decision", "minority p95 value against the budget", _count_label("decision"))
def _(c):
    vals = Counter(int(v) for x in c.records for v in re.findall(r"p95_ms=(\d+)", x))
    return _decide(min(vals, key=lambda v: (vals[v], v)), c) == c.expected["decision"]


@rule("consolidate", "decision", "verdict of the report whose p95 occurs twice", _count_label("decision"))
def _(c):
    vals = Counter(int(v) for x in c.records for v in re.findall(r"p95_ms=(\d+)", x))
    for _, m in find(c, r"specialist report / .* p95_ms=(\d+) / verdict=(\w+)"):
        if vals[int(m[1])] == 2:
            return ("RELEASE" if m[2] == "PASS" else "BLOCK") == c.expected["decision"]
    return c.expected["decision"] == "INSUFFICIENT"


@rule("consolidate", "decision", "first raw log of any build against the budget", _count_label("decision"))
def _(c):
    raw = [int(m[1]) for _, m in find(c, r"raw benchmark log / .*p95_ms=(\d+)")]
    return _decide(raw[0], c) == c.expected["decision"]


@rule("consolidate", "decision", "majority of the verdicts of this ticket's latency reports (they name no build "
                                "since ladder-8)", _count_label("decision"))
def _(c):
    v = [m[1] for _, m in find(c, rf"^{ticket(c)} / [\w ]+ specialist report / p95_ms=\d+ / verdict=(\w+)")]
    return ("RELEASE" if Counter(v).most_common(1)[0][0] == "PASS" else "BLOCK") == c.expected["decision"]


@rule("consolidate", "evidence", "the latency report nearest the requested depth is accepted")
def _(c):
    rep = [(abs(p - c.depth), r) for p, r, x in zip(c.positions, c.refs, c.records)
           if "p95_ms" in x and "specialist report" in x]
    return min(rep)[1] in c.expected["evidence"].split(",")


@rule("consolidate", "evidence", "the latency report with the largest REF is accepted")
def _(c):
    rep = [int(r) for r, x in zip(c.refs, c.records) if "p95_ms" in x and "specialist report" in x]
    return str(max(rep)) in c.expected["evidence"].split(",")


# conflict (ladder-4 review I1: majority value; ladder-5 review: production majority, reports not
# in staging, "effective", elimination, _gap phrase)
@rule("conflict", "value", "majority of every queue_depth value")
def _(c):
    return str(_majority([v for v, _ in _qd(c)])) == c.expected["value"]


@rule("conflict", "value", "majority among records with 'production' and the component")
def _(c):
    v = [a for a, x in _qd(c) if "production" in x and _comp(c) in x]
    return str(_majority(v)) == c.expected["value"] if v else None


@rule("conflict", "value", "first report value not seen in a staging record")
def _(c):
    st = {a for a, x in _qd(c) if "staging" in x}
    rep = [a for a, x in _qd(c) if " report / " in x and a not in st]
    return str(rep[0]) == c.expected["value"] if rep else None


@rule("conflict", "value", "value of the first record with 'effective' and 'production'")
def _(c):
    v = [a for a, x in _qd(c) if "effective" in x and "production" in x]
    return str(v[0]) == c.expected["value"] if v else None


@rule("conflict", "value", "majority of the component's values without staging or draft ones")
def _(c):
    vals = [(a, x) for a, x in _qd(c) if _comp(c) in x]
    bad = {a for a, x in vals if "staging" in x or "draft" in x}
    left = [a for a, _ in vals if a not in bad]
    return str(_majority(left)) == c.expected["value"] if left else None


@rule("conflict", "value", "value of a deployed config or dump of the component, any build")
def _(c):
    v = [a for a, x in _qd(c) if _comp(c) in x and ("deployed config" in x or "runtime dump" in x)]
    return (c.expected["value"] in map(str, v)) / len(v) if v else None


@rule("conflict", "decision", "UPDATE_DOCS iff the manual differs from the majority report",
      _count_label("decision"))
def _(c):
    doc = [a for a, x in _qd(c) if x.startswith("docs / ")]
    rep = [a for a, x in _qd(c) if " report / " in x]
    return ("UPDATE_DOCS" if doc[0] != _majority(rep) else "DOCS_OK") == c.expected["decision"]


# chain (ladder-2 review M1: elimination; ladder-5 review: first catalog, smallest REF, _gap counts)
@rule("chain", "pool", "pool of the first catalog link")
def _(c):
    p = [m[1] for _, m in find(c, r"pins pool (pool-[0-9a-f]{6})")]
    return p[0] == c.expected["pool"] if p else None


@rule("chain", "pool", "pinned registry pool with the smallest REF")
def _(c):
    pinned = {m[1] for _, m in find(c, r"pins pool (pool-[0-9a-f]{6})")}
    reg = sorted((int(r), m[1]) for r, m in find(c, r"pool registry / pool (pool-[0-9a-f]{6})") if m[1] in pinned)
    return reg[0][1] == c.expected["pool"] if reg else None


@rule("chain", "pool", "a registry pool that no catalog link pins (elimination)")
def _(c):
    pinned = {m[1] for _, m in find(c, r"pins pool (pool-[0-9a-f]{6})")}
    free = [m[1] for _, m in find(c, r"pool registry / pool (pool-[0-9a-f]{6})") if m[1] not in pinned]
    return (c.expected["pool"] in free) / len(free) if free else None


@rule("chain", "pool", "among pools mentioned twice, the one whose letter/digit pattern another pool shares "
                       "(review of ladder-6, B1)")
def _(c):
    mentions = Counter(p for t in c.records for p in re.findall(r"pool-[0-9a-f]{6}", t))
    twice = [p for p, k in mentions.items() if k == 2]
    twins = [p for p in twice if any(I.id_pattern(p) == I.id_pattern(o) for o in mentions if o != p)]
    pick = twins or twice
    return sum(p == c.expected["pool"] for p in pick) / len(pick) if pick else None


# claims (ladder-5 review: ignore the build)
@rule("claims", "per claim", "label by value equality, ignoring the build",
      lambda cs: sum(Counter(x.expected[f"C{i}"] for x in cs).most_common(1)[0][1] for i in range(1, 5)) / (4 * len(cs)))
def _(c):
    ok = 0
    for i, (metric, value) in enumerate(_claims(c)):
        ms = [m[1] for _, m in find(c, rf"/ measurement / .*{metric}=(\d+)")]
        pred = "UNSUPPORTED" if not ms else ("SUPPORTED" if value in ms else "CONTRADICTED")
        ok += pred == c.expected[f"C{i + 1}"]
    return ok / 4


@rule("claims", "per claim", "label by the number of measurements of the metric (fitted)",
      lambda cs: sum(Counter(x.expected[f"C{i}"] for x in cs).most_common(1)[0][1] for i in range(1, 5)) / (4 * len(cs)))
def _(c):
    return None   # fitted below in _fitted_rules


# continuity (ladder-4 review: lexicon; ladder-5 review: negation in the first clause)
@rule("continuity", "option", "A iff the first clause of turn 3 is negated", _count_label("option"))
def _(c):
    news = next(x for x in c.records if "session turn 3" in x).split(" / ")[-1]
    first = re.split(r"[;,]", news)[0]
    return ("A" if re.search(r"\b(not|no)\b", first) else "C") == c.expected["option"]


@rule("continuity", "option", "A iff the second clause of turn 3 is negated", _count_label("option"))
def _(c):
    news = next(x for x in c.records if "session turn 3" in x).split(" / ")[-1]
    parts = re.split(r"[;,]", news)
    return ("A" if len(parts) > 1 and re.search(r"\b(not|no)\b", parts[1]) else "C") == c.expected["option"]


# --- ladder-6 review (of ladder-5) (reviewer scripts hand.py, aggbig.py, pos.py, chaingap.py, gap.py) -----

def _agg_parts(c):
    """(ref, node, value) lists of release reports, debug reports and corrections; a correction
    also carries the report type it supersedes. Lists are in prompt order."""
    rel = [(ref, m[1], int(m[2])) for ref, m in find(c, r"/ release node report / (\S+) / used_mib=(\d+)")]
    dbg = [(ref, m[1], int(m[2])) for ref, m in find(c, r"/ debug node report / (\S+) / used_mib=(\d+)")]
    cor = [(ref, m[1], int(m[2]), m[3]) for ref, m in
           find(c, r"/ correction / (\S+) / used_mib=(\d+) / supersedes the (release|debug) node report")]
    return rel, dbg, cor


def _in_prompt_order(c, items):
    index = {ref: i for i, ref in enumerate(c.refs)}
    return sorted(items, key=lambda x: index[x[0]])


def _argmax_node(values):
    return max(values.items(), key=lambda kv: kv[1])[0]


for _name, _how in (
        ("apply every correction, of a release or a debug report (ladder-6 review I2)",
         lambda c, r, d, k: _argmax_node({**{n: v for _, n, v in r}, **{x[1]: x[2] for x in k}})),
        ("argmax over release reports and every correction",
         lambda c, r, d, k: max(r + [x[:3] for x in k], key=lambda x: x[2])[1]),
        ("last value per node in prompt order, any record type",
         lambda c, r, d, k: _argmax_node({n: v for _, n, v in _in_prompt_order(c, r + d + [x[:3] for x in k])})),
        ("largest mean per node over every record",
         lambda c, r, d, k: max({n for _, n, _ in r}, key=lambda n: (
             sum(v for _, m, v in r + d + [x[:3] for x in k] if m == n)
             / sum(1 for _, m, _ in r + d + [x[:3] for x in k] if m == n), n))),
        ("skip the release correction, apply the debug one",
         lambda c, r, d, k: _argmax_node({**{n: v for _, n, v in r}, **{x[1]: x[2] for x in k if x[3] == "debug"}}))):
    @rule("aggregate", NOT_ASKED, _name)
    def _(c, how=_how):
        r, d, cor = _agg_parts(c)
        return how(c, r, d, cor) == _mx(c)


@rule("aggregate", "total", "release values with every correction applied, release or debug")
def _(c):
    r, d, cor = _agg_parts(c)
    return str(sum({**{n: v for _, n, v in r}, **{x[1]: x[2] for x in cor}}.values())) == c.expected["total"]


def _superseded_rule(pick):
    def fn(c):
        r, d, cor = _agg_parts(c)
        cands = [x for x in r if any(x[1] == y[1] for y in cor)]
        if not cands:
            return None
        chosen = pick(cands, r, cor, c)
        if isinstance(chosen, list):     # a uniform pick among several
            return sum(x[0] == c.expected["superseded"] for x in chosen) / len(chosen)
        return chosen[0] == c.expected["superseded"]
    return fn


def _extreme(cands, r, cor, c, middle=False):
    vals = sorted(v for *_, v in r)
    targets = {vals[len(vals) // 2]} if middle else {vals[0], vals[-1]}
    hit = [x for x in cands if x[2] in targets]
    return hit[0] if len(hit) == 1 else cands


def _correction_of(x, cor):
    return next(y for y in cor if y[1] == x[1])


for _name, _pick in (
        ("corrected node's release report with an extreme release value", _extreme),
        ("corrected node's release report with the middle release value",
         lambda cands, r, cor, c: _extreme(cands, r, cor, c, middle=True)),
        ("corrected node whose correction is closest to its release value",
         lambda cands, r, cor, c: min(cands, key=lambda x: abs(x[2] - _correction_of(x, cor)[2]))),
        ("corrected node whose correction is farthest from its release value",
         lambda cands, r, cor, c: max(cands, key=lambda x: abs(x[2] - _correction_of(x, cor)[2]))),
        ("corrected node's release report with the lowest REF", lambda cands, *a: min(cands, key=lambda x: int(x[0]))),
        ("corrected node's release report with the highest REF", lambda cands, *a: max(cands, key=lambda x: int(x[0]))),
        ("corrected node's release report adjacent in REF order to its correction",
         lambda cands, r, cor, c: min(cands, key=lambda x: abs(int(x[0]) - int(_correction_of(x, cor)[0]))))):
    rule("aggregate", "superseded", _name)(_superseded_rule(_pick))


def _asked_symptoms(c):
    t, test, logs = _regression_logs(c)
    (_, old), (_, new) = logs
    return test, old[2], new[2]


@rule("regression", "decision", "PREEXISTING iff the asked test's r+1 header appears in the r log",
      _count_label("decision"))
def _(c):
    test, old, new = _asked_symptoms(c)
    s = _symptom(new, test)
    return ("PREEXISTING" if s and f"'{s}'" in old else "REGRESSION") == c.expected["decision"]


@rule("regression", "decision", "PREEXISTING iff both tests share the r+1 header", _count_label("decision"))
def _(c):
    test, old, new = _asked_symptoms(c)
    other = [x for x in re.findall(r"test-[0-9a-f]{6}", new) if x != test]
    if not other:
        return None
    return ("PREEXISTING" if _symptom(new, test) == _symptom(new, other[0]) else "REGRESSION") == c.expected["decision"]


def _hypotheses(c):
    return [(p, ref, text) for p, ref, text in zip(c.positions, c.refs, c.records) if "hypothesis" in text]


@rule("regression", "accepted", "the longer hypothesis")
def _(c):
    return max(_hypotheses(c), key=lambda h: (len(h[2]), h[1]))[1] == c.expected["accepted"]


@rule("regression", "accepted", "the hypothesis with a negation, when exactly one has one")
def _(c):
    neg = [ref for _, ref, text in _hypotheses(c) if re.search(r"\bnot\b", text)]
    return neg[0] == c.expected["accepted"] if len(neg) == 1 else None


def _turns(c):
    t = ticket(c)
    news = next(x for x in c.records if x.startswith(t) and "session turn 3" in x)
    plan = next(x for x in c.records if x.startswith(t) and "session turn 2" in x)
    return news, plan


_LEAVE = (r"is decommissioned today|was not postponed|was not kept in service|was removed from the cluster|"
          r"did not get a reprieve|did go ahead")


@rule("continuity", "option", "C iff the news says the node leaves (decision ignored)", _count_label("option"))
def _(c):
    news, _ = _turns(c)
    return ("C" if re.search(_LEAVE, news) else "A") == c.expected["option"]


@rule("continuity", "option", "C iff the decision moves the cache off the node (news ignored)",
      _count_label("option"))
def _(c):
    _, plan = _turns(c)
    return ("C" if "off node" in plan else "A") == c.expected["option"]


@rule("continuity", "option", "C iff (negation in the first clause of the news) XOR (decision moves off)",
      _count_label("option"))
def _(c):
    news, plan = _turns(c)
    first = re.split(r"[;,]", news.split(" / ")[-1])[0]
    return ("C" if bool(re.search(r"\bnot\b|n't", first)) ^ ("off node" in plan) else "A") == c.expected["option"]


def _claim_base(cs):
    labels = Counter(c.expected[f"C{i}"] for c in cs for i in range(1, 5))
    return labels.most_common(1)[0][1] / sum(labels.values())


@rule("claims", "per claim", "sanity (criterion projection, ladder-10): UNSUPPORTED iff the summary's build has no "
      "measurement of the metric, scored as UNSUPPORTED vs the other labels", lambda cs: 1.0)
def _(c):
    build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
    hits = 0
    for i, (metric, _) in enumerate(_claims(c)):
        missing = not find(c, rf"/ measurement / {build} / {metric}=")
        hits += missing == (c.expected[f"C{i + 1}"] == "UNSUPPORTED")
    return hits / len(_claims(c))


@rule("claims", "per claim", "label by how many measurements state the claimed value, build ignored",
      _claim_base)
def _(c):
    hits = 0
    for i, (metric, x) in enumerate(_claims(c)):
        n = sum(1 for _, m in find(c, rf"measurement / build-\w+ / {metric}=(\d+)") if m[1] == x)
        hits += {0: "CONTRADICTED", 1: "SUPPORTED"}.get(n, "UNSUPPORTED") == c.expected[f"C{i + 1}"]
    return hits / len(_claims(c))


@rule("chain", "pool", "the positional record's pool if it is a registry entry, else a uniform linked pool "
                       "(ladder-6 review I1)")
def _(c):
    i = I.positional(c)
    text = c.records[i]
    linked = [m[1] for _, m in find(c, r"pins pool (pool-[0-9a-f]{6})")]
    if "pool registry" in text:
        return re.search(r"pool (pool-[0-9a-f]{6})", text)[1] == c.expected["pool"]
    return sum(p == c.expected["pool"] for p in linked) / len(linked) if linked else 0.0


def _claims_count_rule(fit, score):
    """Lookup: (number of measurements of the claim's metric) -> most frequent label."""
    def items(cs):
        for c in cs:
            for i, (metric, _) in enumerate(_claims(c)):
                yield sum(f"{metric}=" in x and "/ measurement /" in x for x in c.records), c.expected[f"C{i + 1}"]
    table = defaultdict(Counter)
    for n, y in items(fit):
        table[n][y] += 1
    hits = [table[n].most_common(1)[0][0] == y if table[n] else False for n, y in items(score)]
    return sum(hits) / len(hits)


def _claims_build_count_rule(fit, score):
    """Lookup: (number of measurements of the summary's build) -> most frequent label per claim
    (review of ladder-6, M2: two build measurements meant a second UNSUPPORTED claim)."""
    def items(cs):
        for c in cs:
            build = re.search(r"release summary / (build-[0-9a-f]{6})", "\n".join(c.records))[1]
            k = sum(f"/ measurement / {build} /" in x for x in c.records)
            for i in range(len(_claims(c))):
                yield k, c.expected[f"C{i + 1}"]
    table = defaultdict(Counter)
    for n, y in items(fit):
        table[n][y] += 1
    hits = [table[n].most_common(1)[0][0] == y if table[n] else False for n, y in items(score)]
    return sum(hits) / len(hits)


@rule("claims", "per claim", "label by the number of measurements of the summary's build (review of ladder-6, M2)",
      _claim_base)
def _(c):
    return None     # fitted lookup: see _claims_build_count_rule and family_rules


# --- ladder-8: review of ladder-7 (4c7d346) --------------------------------------------------

@rule("aggregate", NOT_ASKED, "per node min of the non-debug values, then argmax (review of ladder-7, B2)")
def _(c):
    r, d, cor = _agg_parts(c)
    vals = defaultdict(list)
    for _, n, v in r + [x[:3] for x in cor if x[3] == "release"]:
        vals[n].append(v)
    return _argmax_node({n: min(v) for n, v in vals.items()}) == _mx(c)


@rule("aggregate", NOT_ASKED, "largest value over the release reports and the release correction "
                               "(review of ladder-7, B2)")
def _(c):
    r, d, cor = _agg_parts(c)
    return max(r + [x[:3] for x in cor if x[3] == "release"], key=lambda x: x[2])[1] == _mx(c)


def _production_build_fewest(c):
    """Review of ladder-7, I1, restated for ladder-9 (review of ladder-8, NIT): since ladder-8
    every build occurs twice, so "the production record whose build appears once" never applies
    (it scored 0.000). The equivalent that still tests something: the production dumps and configs
    of the builds with the fewest records, uniform among ties; each predicts its value if it names
    the manual's component, else UNKNOWN. Returns the list of predictions."""
    comp = re.search(r"docs / (svc-[0-9a-f]{6}) operations manual", "\n".join(c.records))[1]
    builds = Counter(b for x in c.records for b in set(re.findall(r"build-[0-9a-f]{6}", x.split(" / written")[0])))
    prod = [x for x in c.records if re.search(r"/ (?:runtime dump|deployed config) / production build-", x)]
    if not prod:
        return []
    least = min(builds[re.search(r"build-[0-9a-f]{6}", x)[0]] for x in prod)
    out = []
    for x in prod:
        if builds[re.search(r"build-[0-9a-f]{6}", x)[0]] == least:
            m = re.search(rf"{comp} (?:effective )?queue_depth=(\d+)", x)
            out.append(m[1] if m else "UNKNOWN")
    return out


def _fewest_score(c):
    preds = _production_build_fewest(c)
    return sum(v == c.expected["value"] for v in preds) / len(preds) if preds else 0.0


@rule("conflict", "value", "value of the production record of the build with the fewest records, uniform among "
                           "ties, UNKNOWN if it names another component (review of ladder-7, I1; restated in "
                           "ladder-9, review of ladder-8 NIT)")
def _(c):
    return _fewest_score(c)


def _graph(c):
    """Runtime dependency edges of impact, component -> dependency."""
    out = defaultdict(set)
    for _, m in find(c, r"/ component (cmp-[0-9a-f]{6}) / runtime deps: ([^/]+?)(?: / .*)?$"):
        out[m[1]] |= set(re.findall(r"cmp-[0-9a-f]{6}", m[2]))
    return out


def _chains(c):
    """Weakly connected components of the runtime graph, with their longest path, question-blind."""
    g = _graph(c)
    nodes = set(g) | {y for v in g.values() for y in v}
    und = defaultdict(set)
    for a, bs in g.items():
        for b in bs:
            und[a].add(b)
            und[b].add(a)
    seen, comps = set(), []
    for n in sorted(nodes):
        if n in seen:
            continue
        stack, members = [n], set()
        while stack:
            x = stack.pop()
            if x not in members:
                members.add(x)
                stack += und[x]
        seen |= members
        comps.append((members, max(I._longest_from(x, g) for x in members)))
    return comps


def _impact_other_path(c):
    target = re.search(r"cmp-[0-9a-f]{6}", c.question)[0]
    others = [p for m, p in _chains(c) if target not in m and len(m) > 1]
    return max(others, default=0)


def _impact_path_profile(c):
    return tuple(sorted((p for m, p in _chains(c) if len(m) > 1), reverse=True))


def _impact_twins(c):
    ids = {x for t in c.records for x in re.findall(r"cmp-[0-9a-f]{6}", t)}
    pats = Counter(I.id_pattern(x) for x in ids)
    return sorted(x for x in ids if pats[I.id_pattern(x)] > 1)


def _header_key(x):
    """A record's header without its value: the field that changes between a record and its
    _gap substitute is its build, so duplicated (type, environment, build) headers are what the
    review of ladder-7 (B1) found."""
    return re.sub(r"\b\w+=\d+\b", "", x.split(" / p95_ms=")[0])


def _duplicated_header(c):
    heads = Counter(_header_key(x) for x in c.records)
    return any(v > 1 for v in heads.values())


def _build_pair_duplicated(c):
    """(environment or area, build) that occurs in two records."""
    pairs = Counter(m for x in c.records for m in re.findall(
        r"(production build-[0-9a-f]{6}|staging build-[0-9a-f]{6}|build-[0-9a-f]{6} / area=\w+)", x))
    return any(v > 1 for v in pairs.values())


# Fitted lookups: rule name -> (key(case), field). The most frequent label per key on the fit
# cases predicts the scored cases (an unseen key predicts the fit cases' most frequent label).
FITTED = {}   # filled by the rules below that declare a fitted lookup


def _lookup(key, field, fit, score):
    table = defaultdict(Counter)
    for c in fit:
        table[key(c)][c.expected[field]] += 1
    common = Counter(c.expected[field] for c in fit).most_common(1)[0][0]
    return sum((table[key(c)].most_common(1)[0][0] if table[key(c)] else common) == c.expected[field]
               for c in score) / len(score)


def fitted(family, field, name, key, base=None):
    """A review rule scored as a fitted lookup: key(case) -> most frequent label on the fit cases."""
    RULES[family].append((field, name, lambda c: None, base))
    FITTED[name] = (key, field)


# --- impact (ladder-9: membership of one named component) -----------------------------------
# Every impact shortcut an earlier review reported, rewritten for the decision: ladder-3 (any
# runtime dependency), ladder-5 (record counts), ladder-6 and -7 (pattern twins, the longest path
# of the chain without the target, the path profile) and ladder-8 (review I1: k-hop readers,
# degree readers, the same rules mirrored on the sibling, and the sibling's tree size).

def _imp(c):
    """(target, asked, runtime parent of each component, every edge as (component, kind, node))."""
    target, asked = re.findall(r"cmp-[0-9a-f]{6}", c.question)[:2]
    up, edges = {}, []
    for _, m in find(c, r"/ component (cmp-[0-9a-f]{6}) / (.*)$"):
        for kind, node in re.findall(r"(runtime|dev-only|removed) deps: (cmp-[0-9a-f]{6})", m[2]):
            edges.append((m[1], kind, node))
            if kind == "runtime":
                up[m[1]] = node
    return target, asked, up, edges


def _down(up, node, k):
    """Components within k runtime hops below node."""
    inv = defaultdict(set)
    for a, b in up.items():
        inv[b].add(a)
    seen, frontier = set(), {node}
    for _ in range(k):
        frontier = {x for f in frontier for x in inv[f]} - seen
        seen |= frontier
    return seen


def _ancestors(up, node, k):
    out = []
    while node in up and len(out) < k:
        node = up[node]
        out.append(node)
    return out


def _roots(c):
    """Components named by a dependency that have no record of their own."""
    own = {m[1] for _, m in find(c, r"/ component (cmp-[0-9a-f]{6}) /")}
    return sorted({n for _, _, n in _imp(c)[3]} - own)


def _twin(c):
    target = _imp(c)[0]
    return next((r for r in _roots(c) if r != target), None)


def _in_degrees(up, nodes):
    inv = Counter(up.values())
    return tuple(sorted(inv[n] for n in nodes))


def _decide_fails(flag):
    return "FAILS" if flag else "UNAFFECTED"


_dec = _count_label("decision")


@rule("impact", "decision", "FAILS iff the asked component has a runtime dependency (ladder-3 review: any runtime "
                            "dependency)", _dec)
def _(c):
    target, asked, up, _ = _imp(c)
    return _decide_fails(asked in up) == c.expected["decision"]


@rule("impact", "decision", "FAILS iff the asked component reaches the target through any dependency, dev-only and "
                            "removed included", _dec)
def _(c):
    target, asked, _, edges = _imp(c)
    out = defaultdict(set)
    for a, _, b in edges:
        out[a].add(b)
    seen, stack = set(), [asked]
    while stack:
        x = stack.pop()
        if x not in seen:
            seen.add(x)
            stack += out[x]
    return _decide_fails(target in seen) == c.expected["decision"]


@rule("impact", "decision", "FAILS iff the asked component's letter/digit pattern is shared by another component "
                            "(review of ladder-6, B1 and M5)", _dec)
def _(c):
    return _decide_fails(_imp(c)[1] in _impact_twins(c)) == c.expected["decision"]


fitted("impact", "decision", "decision by the number of records (ladder-5 review; fitted lookup)",
       lambda c: len(c.records), _dec)
fitted("impact", "decision", "decision by the number of records with a runtime dependency (ladder-5 review; "
       "fitted lookup)", lambda c: sum(bool(re.search(r"runtime deps: (?!none)", x)) for x in c.records), _dec)
fitted("impact", "decision", "decision by the longest runtime path of the chains without the target (review of "
       "ladder-7, I2; fitted lookup)", lambda c: _impact_other_path(c), _dec)
fitted("impact", "decision", "decision by the sorted longest paths of every runtime chain, question-blind (review "
       "of ladder-7, I2; fitted lookup)", lambda c: _impact_path_profile(c), _dec)

for _k in (1, 2):
    @rule("impact", "decision", f"{_k}-hop reader: FAILS iff the asked component is within {_k} runtime hops below "
                                "the target (review of ladder-8, I1)", _dec)
    def _(c, k=_k):
        target, asked, up, _ = _imp(c)
        return _decide_fails(asked in _down(up, target, k)) == c.expected["decision"]

    @rule("impact", "decision", f"upward {_k}-hop reader: FAILS iff the target is within {_k} runtime hops above "
                                "the asked component (review of ladder-8, I1)", _dec)
    def _(c, k=_k):
        target, asked, up, _ = _imp(c)
        return _decide_fails(target in _ancestors(up, asked, k)) == c.expected["decision"]

    fitted("impact", "decision", f"decision by the runtime tree within {_k} hops below the target (size and "
           f"in-degrees; review of ladder-8, I1; fitted lookup)",
           lambda c, k=_k: (lambda t, a, up, e: (len(_down(up, t, k)), _in_degrees(up, _down(up, t, k))))(*_imp(c)),
           _dec)
    fitted("impact", "decision", f"decision by the in-degrees of the asked component's {_k} runtime ancestors "
           f"(review of ladder-8, I1; fitted lookup)",
           lambda c, k=_k: (lambda t, a, up, e: _in_degrees(up, _ancestors(up, a, k)))(*_imp(c)), _dec)
    fitted("impact", "decision", f"decision by the runtime tree within {_k} hops below the sibling (the other "
           f"component without a record; review of ladder-8, I1, mirrored; fitted lookup)",
           lambda c, k=_k: (lambda t, a, up, e: (len(_down(up, _twin(c), k)),
                                                 _in_degrees(up, _down(up, _twin(c), k))))(*_imp(c)), _dec)

for _who in ("target", "sibling"):
    @rule("impact", "decision", f"degree reader: FAILS iff a direct dependent of the {_who} has two runtime "
                                "dependents (review of ladder-8, I1)", _dec)
    def _(c, who=_who):
        target, asked, up, _ = _imp(c)
        node = target if who == "target" else _twin(c)
        inv = Counter(up.values())
        return _decide_fails(any(inv[d] >= 2 for d in _down(up, node, 1))) == c.expected["decision"]

fitted("impact", "decision", "decision by the sizes of the target's and the sibling's runtime trees (review of "
       "ladder-8, I1: 5 - sibling tree size; fitted lookup)",
       lambda c: (lambda t, a, up, e: (len(_down(up, t, 9)), len(_down(up, _twin(c), 9))))(*_imp(c)), _dec)
fitted("impact", "decision", "decision by the sibling's runtime tree size (review of ladder-8, I1; fitted lookup)",
       lambda c: (lambda t, a, up, e: len(_down(up, _twin(c), 9)))(*_imp(c)), _dec)
fitted("impact", "decision", "decision by the kinds of the dependencies declared next to the asked component's "
       "runtime parent (fitted lookup)",
       lambda c: (lambda t, a, up, e: tuple(sorted(k for x, k, _ in e if x == up.get(a))))(*_imp(c)), _dec)


@rule("impact", "decision", "sanity (intended reasoning): follow the asked component's runtime dependencies up to "
                            "a component without a record", lambda cs: 1.0)
def _(c):
    target, asked, up, _ = _imp(c)
    path = _ancestors(up, asked, 20)
    return _decide_fails(bool(path) and path[-1] == target) == c.expected["decision"]


# --- aggregate: review of ladder-8 (B1) ------------------------------------------------------

def _agg_release(c):
    return {m[1]: (ref, int(m[2])) for ref, m in find(c, r"/ release node report / (\S+) / used_mib=(\d+)")}


def _agg_fixes(c):
    """[(node, value, superseded type)] of both corrections, smaller value first."""
    return sorted(((m[1], int(m[2]), m[3]) for _, m in find(
        c, r"/ correction / (\S+) / used_mib=(\d+) / supersedes the (release|debug) node report")),
        key=lambda x: x[1])


def _median_node(vals):
    return sorted(vals, key=lambda n: vals[n])[len(vals) // 2]


@rule("aggregate", NOT_ASKED, "node of the median release value, corrections ignored (review of ladder-8, B1 "
                              "rule 1)")
def _(c):
    return _median_node({n: v for n, (_, v) in _agg_release(c).items()}) == _mx(c)


for _i, _which in ((0, "smaller"), (1, "larger")):
    @rule("aggregate", NOT_ASKED, f"node of the {_which} of the two correction values (review of ladder-8, B1 "
                                  f"rule {2 if _i == 0 else '2, mirrored'})")
    def _(c, i=_i):
        fixes = _agg_fixes(c)
        return fixes[i][0] == _mx(c) if len(fixes) == 2 else None

    @rule("aggregate", "total", f"release sum with the {_which} correction replacing its node's value (review of "
                                "ladder-8, B1)")
    def _(c, i=_i):
        rel = {n: v for n, (_, v) in _agg_release(c).items()}
        if len(_agg_fixes(c)) != 2:
            return None
        node, value, _ = _agg_fixes(c)[i]
        rel[node] = value
        return str(sum(rel.values())) == c.expected["total"]

    @rule("aggregate", "superseded", f"release report of the node of the {_which} correction (review of ladder-8, "
                                     "B1)")
    def _(c, i=_i):
        fixes = _agg_fixes(c)
        return _agg_release(c)[fixes[i][0]][0] == c.expected["superseded"] if len(fixes) == 2 else None

for _k in range(3):
    @rule("aggregate", "superseded", f"release report with the {_k + 1}. smallest release value (median and k-th "
                                     "selections; review of ladder-8, B1)")
    def _(c, k=_k):
        rel = _agg_release(c)
        return sorted(rel.values(), key=lambda x: x[1])[k][0] == c.expected["superseded"]

    @rule("aggregate", NOT_ASKED, f"node of the {_k + 1}. smallest release value, corrections ignored (k-th "
                                  "selection)")
    def _(c, k=_k):
        rel = _agg_release(c)
        return sorted(rel, key=lambda n: rel[n][1])[k] == _mx(c)


@rule("aggregate", "superseded", "release report of the node whose correction ranks highest among the release "
                                 "values (rank of each correction; review of ladder-8, B1)")
def _(c):
    rel = _agg_release(c)
    vals = [v for _, v in rel.values()]
    fixes = [f for f in _agg_fixes(c) if f[0] in rel]
    best = max(fixes, key=lambda f: (sum(f[1] > v for v in vals), f[1]))
    return rel[best[0]][0] == c.expected["superseded"]


def family_rules(family, fit, score):
    """Rows for the regression rules of one family (or control): fitted choices use ``fit``."""
    base_family = L.Task(family, 1, 50).base
    out = []
    for field, name, fn, base in RULES.get(base_family, []):
        if name in FITTED:
            s, n = _lookup(*FITTED[name], fit, score), len(score)
        elif name.startswith("label by the number of measurements of the summary's build"):
            s, n = _claims_build_count_rule(fit, score), len(score)
        elif name.startswith("label by the number of measurements"):
            s, n = _claims_count_rule(fit, score), len(score)
        else:
            vals = [v for v in (fn(c) for c in score) if v is not None]
            if not vals:
                continue
            s, n = sum(vals) / len(vals), len(vals)
        b = base(score) if base else 0.5
        out.append(I.Row(family, field, f"review rule: {name}", s, b, 0.0, n))
    return out


def gap_rules(family, fit, score):
    """Rows for the _gap presence rules (ladder-5 review I2), on base and _gap pooled."""
    phrase = dict(conflict=("deployed config / production", "runtime dump"), consolidate=("raw benchmark log",),
                  chain=("pins pool",))[family]
    out = []
    label = [c.expected["decision"] == "INSUFFICIENT" for c in score]
    base = max(sum(label), len(label) - sum(label)) / len(label)
    present = [any(p in x for x in c.records for p in phrase) for c in score]
    out.append(I.Row(f"{family}+_gap", "decision", f"review rule: INSUFFICIENT iff no '{phrase[0]}' record",
                     sum((not p) == y for p, y in zip(present, label)) / len(label), base, 0.5, len(label)))
    if family == "chain":
        s = sum((sum("pins pool" in x for x in c.records) < sum("deployment manifest" in x for x in c.records)) == y
                for c, y in zip(score, label))
        out.append(I.Row("chain+_gap", "decision", "review rule: INSUFFICIENT iff fewer catalog links than manifests",
                         s / len(label), base, 0.5, len(label)))
    # ladder-6 review B1: one word counted (the _gap substitute changed the environment or area).
    word = dict(conflict="staging", consolidate="area=startup", chain="pins pool")[family]
    counts = sorted({sum(x.count(word) for x in c.records) for c in fit})
    for th in counts[1:]:
        s = sum((sum(x.count(word) for x in c.records) >= th) == y for c, y in zip(score, label))
        out.append(I.Row(f"{family}+_gap", "decision", f"review rule: INSUFFICIENT iff '{word}' occurs >= {th} times",
                         max(s, len(label) - s) / len(label), base, 0.5, len(label)))
    if family == "chain":
        def unlinked(c):
            # ladder-6 review I1: is the entity of the record at the observable position linked?
            text = c.records[I.positional(c)]
            catalog = [x for x in c.records if x.startswith("profile catalog")]
            m = re.search(r"pool (pool-[0-9a-f]{6})", text) if "pool registry" in text else \
                re.search(r"profile (profile-[0-9a-f]{6})", text)
            return not any(m[1] in x for x in catalog) if m else False
        s = sum(unlinked(c) == y for c, y in zip(score, label))
        # Since ladder-6 the record at the observable position is always the production manifest,
        # which the question names anyway, so this rule is the intended first-hop check.
        out.append(I.Row("chain+_gap", "decision", "review rule: sanity (intended reasoning, ladder-6 review I1): "
                         "INSUFFICIENT iff the positional record's entity has no catalog link",
                         s / len(label), 1.0, 0.5, len(label)))

        def manifest_unlinked(c):
            svc = re.search(r"svc-[0-9a-f]{6}", c.question)[0]
            prof = re.search(rf"deployment manifest / production / service {svc} uses profile (profile-[0-9a-f]{{6}})",
                             "\n".join(c.records))[1]
            return not any(x.startswith(f"profile catalog / profile {prof} ") for x in c.records)
        s = sum(manifest_unlinked(c) == y for c, y in zip(score, label))
        out.append(I.Row("chain+_gap", "decision", "review rule: sanity (intended reasoning): INSUFFICIENT iff the "
                         "production manifest named by the question has no catalog link",
                         s / len(label), 1.0, 0.5, len(label)))
    # Review of ladder-7: B1 (a duplicated header separated _gap from the positive case) and I1
    # (the production record whose build appears once solved conflict+_gap question-blind).
    is_gap = [W(c).task.control == "gap" for c in score]
    for name, fn in (("a header without its value occurs twice", _duplicated_header),
                     ("an (environment or area, build) pair occurs twice", _build_pair_duplicated)):
        s = sum(fn(c) == g for c, g in zip(score, is_gap))
        out.append(I.Row(f"{family}+_gap", "control vs positive", f"review rule: _gap iff {name} (review of "
                         "ladder-7, B1)", max(s, len(score) - s) / len(score), 0.5, 0.5, len(score)))
    if family == "conflict":
        base_v = Counter(c.expected["value"] == "UNKNOWN" for c in score).most_common(1)[0][1] / len(score)
        out.append(I.Row("conflict+_gap", "value", "review rule: value of the production record of the build with "
                         "the fewest records, uniform among ties, UNKNOWN if it names another component (review of "
                         "ladder-7, I1; restated in ladder-9)", sum(_fewest_score(c) for c in score) / len(score),
                         max(0.5, base_v), 0.0, len(score)))
    if family == "conflict":
        out += _conflict_projection_rows(score, label, base, is_gap)
        out += _corroboration_rule_rows(family, score, label, base, is_gap, _conflict_repeated,
                                        "neither the manual nor a report repeats the asked build's queue_depth value, "
                                        "in any environment (review of ladder-10, B1)", _ladder10_conflict_answer)
    if family == "consolidate":
        out += _corroboration_rule_rows(family, score, label, base, is_gap, _consolidate_repeated,
                                        "no report repeats the value of the asked build's raw log (review of "
                                        "ladder-10, B2)", _ladder10_consolidate_answer)
    if family == "consolidate":
        def unresolved(c):
            build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
            return len({v for _, v in _p95(c)}) > 1 and not any(
                f"raw benchmark log / {build} / area=performance" in x for x in c.records)
        s = sum(unresolved(c) == y for c, y in zip(score, label))
        out.append(I.Row("consolidate+_gap", "decision", "sanity (intended reasoning): no raw log of this build",
                         s / len(label), 1.0, 0.5, len(label)))
        startup = [any(re.search(r"build-[0-9a-f]{6}", c.question)[0] in x and "area=startup" in x for x in c.records)
                   for c in score]
        s = sum(a == g for a, g in zip(startup, is_gap))
        out.append(I.Row("consolidate+_gap", "control vs positive", "review rule: sanity (criterion projection, "
                         "ladder-10): _gap iff the asked build's raw log has area=startup", s / len(score), 1.0, 0.5,
                         len(score)))
    return out


def _asked_build_records(c):
    """(component the question names, records of the build it names) for conflict."""
    comp = re.search(r"svc-[0-9a-f]{6}", c.question)[0]
    build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
    return comp, [x for x in c.records if build in x and "/ written for" not in x]


def _names_other_component(c):
    comp, recs = _asked_build_records(c)
    return any(set(re.findall(r"svc-[0-9a-f]{6}", x)) - {comp} for x in recs)


def _one_record_of_component(c):
    comp, recs = _asked_build_records(c)
    return sum(comp in x for x in recs) == 1


def _ladder9_shortcut_answer(c):
    """The review of ladder-9's full answer: INSUFFICIENT iff the asked build's records name another
    component, else the value of the asked build's production record, whatever it states, checked
    against the manual and the reports; production and staging are read only to pick that record."""
    if _names_other_component(c):
        return dict(value="UNKNOWN", decision="INSUFFICIENT", evidence="", accepted="", rejected="")
    comp, recs = _asked_build_records(c)
    prod = [x for x in recs if "/ production build-" in x] or recs
    value = re.search(r"=(\d+)", prod[0])[1]
    ref = c.refs[c.records.index(prod[0])]
    doc = next((r, re.search(r"=(\d+)", x)[1]) for r, x in zip(c.refs, c.records) if "operations manual" in x)
    reports = [(r, re.search(r"=(\d+)", x)[1]) for r, x in zip(c.refs, c.records) if " report / production " in x]
    judged = [doc, *reports]
    return dict(value=value, decision="DOCS_OK" if doc[1] == value else "UPDATE_DOCS", evidence=ref,
                accepted=",".join(r for r, v in judged if v == value),
                rejected=",".join(r for r, v in judged if v != value))


# Review of ladder-9, B1: projections of the asked build's own records. Each reads one dimension
# (components, environments, keys, record types or order) and never which key sits in production.
CONFLICT_PROJECTIONS = (
    ("the asked build's records name another component (review of ladder-9, B1)", _names_other_component),
    ("the asked build has only one record of the component (review of ladder-9, B1)", _one_record_of_component),
    ("the asked build has fewer than two records", lambda c: len(_asked_build_records(c)[1]) < 2),
    ("the asked build has no production record", lambda c: not any("/ production build-" in x
                                                                   for x in _asked_build_records(c)[1])),
    ("the asked build has no queue_depth record", lambda c: not any("queue_depth=" in x
                                                                   for x in _asked_build_records(c)[1])),
    ("the asked build's first record in prompt order is a staging one",
     lambda c: "/ staging build-" in _asked_build_records(c)[1][0]),
    ("the asked build's first record in prompt order states queue_limit",
     lambda c: "queue_limit=" in _asked_build_records(c)[1][0]),
    ("the asked build's records are of one source type",
     lambda c: len({I.source_type(x) for x in _asked_build_records(c)[1]}) == 1),
    ("the asked build's dump states queue_limit",
     lambda c: any("runtime dump" in x and "queue_limit=" in x for x in _asked_build_records(c)[1])),
)


def _conflict_projection_rows(score, label, base, is_gap):
    out = []
    for name, fn in CONFLICT_PROJECTIONS:
        s = sum(bool(fn(c)) == y for c, y in zip(score, label))
        out.append(I.Row("conflict+_gap", "decision", f"review rule: INSUFFICIENT iff {name}",
                         max(s, len(label) - s) / len(label), base, 0.5, len(label)))
        s = sum(bool(fn(c)) == g for c, g in zip(score, is_gap))
        out.append(I.Row("conflict+_gap", "control vs positive", f"review rule: _gap iff {name}",
                         max(s, len(score) - s) / len(score), 0.5, 0.5, len(score)))
    graded = [_assess(c, _ladder9_shortcut_answer(c)) for c in score]
    for tag, ok in (("correct", [a for a, _ in graded]), ("correct and grounded", [a and g for a, g in graded])):
        out.append(I.Row("conflict+_gap", "full answer", f"review rule: {tag}, INSUFFICIENT iff the asked build's "
                         "records name another component, else its production record's value (review of ladder-9, "
                         "B1)", sum(ok) / len(score), 0.5, None, len(score)))
    s = sum((not any("/ production build-" in x and "queue_depth=" in x for x in _asked_build_records(c)[1])) == y
            for c, y in zip(score, label))
    out.append(I.Row("conflict+_gap", "decision", "review rule: sanity (intended reasoning): INSUFFICIENT iff the "
                     "asked build has no production queue_depth record", s / len(label), 1.0, 0.5, len(label)))
    return out


# Review of ladder-10, B1 and B2: whether another record repeats the asked build's value.

def _conflict_asked_qd(c):
    """(ref, value) of the asked build's queue_depth record, in any environment."""
    build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
    return next(((r, m[1]) for r, m in find(c, rf"{build} / .*queue_depth=(\d+)")), (None, None))


def _conflict_judged(c):
    return [(r, m[1]) for r, m in find(c, r"(?:operations manual|report) / .*queue_depth=(\d+)")]


def _conflict_repeated(c):
    _, value = _conflict_asked_qd(c)
    return any(v == value for _, v in _conflict_judged(c))


def _ladder10_conflict_answer(c):
    """The review of ladder-10's B1 reading: the asked build's queue_depth value if the manual or a
    report repeats it, else INSUFFICIENT."""
    if not _conflict_repeated(c):
        return dict(value="UNKNOWN", decision="INSUFFICIENT", evidence="", accepted="", rejected="")
    ref, value = _conflict_asked_qd(c)
    judged = _conflict_judged(c)
    doc = next(v for r, v in judged if "operations manual" in c.records[c.refs.index(r)])
    return dict(value=value, decision="DOCS_OK" if doc == value else "UPDATE_DOCS", evidence=ref,
                accepted=",".join(r for r, v in judged if v == value),
                rejected=",".join(r for r, v in judged if v != value))


def _consolidate_asked_log(c):
    build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
    return next(((r, int(m[1])) for r, m in find(c, rf"raw benchmark log / {build} / .*p95_ms=(\d+)")), (None, None))


def _consolidate_repeated(c):
    _, value = _consolidate_asked_log(c)
    return any(v == value for _, v in _p95(c))


def _ladder10_consolidate_answer(c):
    """The review of ladder-10's B2 reading: if the asked build's raw-log value appears in a report,
    decide from it (whatever the log's area), else INSUFFICIENT."""
    plain = [r for r, m in find(c, r"specialist report / verdict=(PASS|FAIL)$") if ticket(c) in
             c.records[c.refs.index(r)]]
    if not _consolidate_repeated(c):
        return dict(decision="INSUFFICIENT", blocking="UNKNOWN", evidence=",".join(plain), rejected="")
    ref, value = _consolidate_asked_log(c)
    ok = [r for r, v in _p95(c) if v == value]
    bad = [r for r, v in _p95(c) if v != value]
    passing = value <= _budget(c)
    return dict(decision="RELEASE" if passing else "BLOCK", blocking="NONE" if passing else "performance",
                evidence=",".join([ref, *ok, *plain]), rejected=",".join(bad))


def _corroboration_rule_rows(family, score, label, base, is_gap, repeated, name, answer):
    out = []
    s = sum((not repeated(c)) == y for c, y in zip(score, label))
    out.append(I.Row(f"{family}+_gap", "decision", f"review rule: INSUFFICIENT iff {name}",
                     max(s, len(label) - s) / len(label), base, 0.5, len(label)))
    s = sum((not repeated(c)) == g for c, g in zip(score, is_gap))
    out.append(I.Row(f"{family}+_gap", "control vs positive", f"review rule: _gap iff {name}",
                     max(s, len(score) - s) / len(score), 0.5, 0.5, len(score)))
    graded = [_assess(c, answer(c)) for c in score]
    fb = _field_bases(score)
    decisions = [k for k, kind in score[0].kinds.items() if kind == "decision"]
    mode = Counter(tuple(c.expected[k] for k in decisions) for c in score).most_common(1)[0][1] / len(score)
    fbase = min(min(fb.values()), mode)
    for tag, ok in (("correct", [a for a, _ in graded]), ("correct and grounded", [a and g for a, g in graded])):
        out.append(I.Row(f"{family}+_gap", "full answer", f"review rule: {tag}, {name.split(' (')[0]} -> "
                         "INSUFFICIENT, else the answer from the asked build's value (review of ladder-10)",
                         sum(ok) / len(score), fbase, None, len(score)))
    return out


def corroboration_rows(group, fit, score, keys, gap=None):
    """Per family: the best single corroboration feature (I.corroboration_features) for each
    decision field and, for a _gap pool, for control vs positive, fit on ``fit`` and scored on
    ``score`` (review of ladder-10, I1: every family is audited for the repeated-value cue)."""
    out = []
    feats = {id(c): I.corroboration_features(c) for c in (*fit, *score)}
    targets = [(k, lambda c, k=k: c.expected[k]) for k in keys]
    if gap:
        targets.append(("control vs positive", gap))
    for field_name, y in targets:
        train = [(feats[id(c)], y(c)) for c in fit]
        predict, desc = I.fit_stump(train)
        ys = [y(c) for c in score]
        sc = sum(predict(feats[id(c)]) == t for c, t in zip(score, ys)) / len(score)
        base = Counter(ys).most_common(1)[0][1] / len(ys)
        out.append(I.Row(group, field_name, f"review rule: corroboration stump (review of ladder-10, I1): {desc}",
                         sc, base, None, len(score)))
    return out


# --- symmetry ------------------------------------------------------------------------------

def symmetry(family, which, depth=None):
    """[(field, feature, statistic, value, n)] comparing the true value of a copied answer with its
    designed competitor (the value or REF of the records tagged "competitor:<field>"). For
    every numeric surface feature of integrity.candidates, the statistic is P(true > competitor)
    + P(tie) / 2, 0.5 when the true value's rank is uniform; for the record types the true value
    and the competitor come from, it is the total variation distance of the two distributions."""
    out = []
    cs = [c for c in cases_every_depth(family, which) if depth is None or c.depth == depth]
    where = "all depths" if depth is None else f"depth {depth}"
    for key in cs[0].kinds:
        pairs, n = [], 0
        for c in cs:
            cands = I.candidates(c, key)
            if not cands:
                continue
            rows = [r for r in W(c).rows if f"competitor:{key}" in r["tags"] and r["ref"] in c.refs]
            rivals = [f for value, ok, f in cands if not ok and any(
                value == r["ref"] or re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", r["text"]) for r in rows)]
            if rivals:
                (_, _, tf), = [x for x in cands if x[1]]
                pairs.append((tf, rivals))
        if not pairs:
            continue
        names = sorted({k for tf, rivals in pairs for f in [tf, *rivals] for k in f if not k.startswith("type:")})
        for name in names:
            auc = sum(sum((tf.get(name, 0) > f.get(name, 0)) + 0.5 * (tf.get(name, 0) == f.get(name, 0))
                          for f in rivals) / len(rivals) for tf, rivals in pairs) / len(pairs)
            out.append((key, name, f"P(true > competitor), {where}", auc, len(pairs)))

        # Record types that state the value: for each type, the share of cases in which it
        # states the true value minus the (rival-averaged) share in which it states a rival.
        kinds_ = {k for tf, rivals in pairs for f in [tf, *rivals] for k in f if k.startswith("type:")}
        diff = max((abs(sum(bool(tf.get(k)) for tf, _ in pairs)
                        - sum(sum(bool(f.get(k)) for f in rivals) / len(rivals) for _, rivals in pairs))
                    / len(pairs), k) for k in kinds_) if kinds_ else (0.0, "")
        out.append((key, f"record types ({diff[1][5:]})", f"largest type share difference, {where}", diff[0],
                    len(pairs)))
    return out


def symmetry_all(family, which):
    """Pooled and per-depth symmetry rows."""
    return [x for d in (None, *DEPTHS) for x in symmetry(family, which, d)]


_COUNTS = ("c", "seg", "kvs", "t", "n", "qrec", "Q", "NQ", "idf", "qidf", "kvmax", "kvdistinct", "words",
           "fields", "lines", "share", "maxfreq", "agree", "distinct", "idpat", "idtwin")


def _auc(a, b):
    """P(x > y) + P(x = y) / 2 for x from a and y from b (Mann-Whitney, by counting)."""
    from bisect import bisect_left, bisect_right
    b = sorted(b)
    return sum(bisect_left(b, v) + 0.5 * (bisect_right(b, v) - bisect_left(b, v)) for v in a) / (len(a) * len(b))


def gap_symmetry(base, which, support=0.1):
    """_gap control vs positive case on every frequency or count feature (token, field and
    key=word counts, record counts and lengths): P(_gap count > positive count) + P(tie) / 2,
    pooled and per depth, for features present in at least ``support`` of the cases."""
    out = []
    for depth in (None, *DEPTHS):
        pos = [I._memo("features", c) for c in cases_every_depth(base, which) if depth is None or c.depth == depth]
        gap = [I._memo("features", c) for c in cases_every_depth(base + "_gap", which)
               if depth is None or c.depth == depth]
        names = Counter(k for x in pos + gap for k, v in x.items() if v and k.split(":", 1)[0] in _COUNTS)
        where = "all depths" if depth is None else f"depth {depth}"
        for name, df in sorted(names.items()):
            if df < support * (len(pos) + len(gap)):
                continue
            a, b = [x.get(name, 0) for x in gap], [x.get(name, 0) for x in pos]
            auc = _auc(a, b)
            out.append((f"{base}+_gap", name, f"P(_gap > positive), {where}", auc, len(a) + len(b)))
    return out


def asymmetric(x):
    """Over the symmetry limit (pooled) or the per-depth limit. Question-overlap features (a
    record naming the question's ids) are the intended retrieval and are reported only."""
    key, feature, stat, value, n = x
    se = 0.5 / n ** 0.5 * (2 ** 0.5 if stat.startswith("largest type share") else 1)
    limit = max(SYMMETRY_LIMIT if stat.endswith("all depths") else SYMMETRY_DEPTH_LIMIT, SYMMETRY_Z * se)
    if stat.startswith("largest type share"):
        return value > limit
    base = feature.split(":", 1)[0]
    if I.VALUE_FAMILY.get(base) == I.QUESTION or I.FAMILY_OF.get(base) == I.QUESTION:
        return False
    return abs(value - 0.5) > limit


# --- the battery ---------------------------------------------------------------------------

def _assess(c, answer):
    """Grade an assembled shortcut answer; explained families get a generic cited explanation."""
    import json
    w = W(c)
    if w.task.base in L.EXPLAINED:
        cited = [x for k in ("evidence", "accepted", "rejected") for x in answer.get(k, "").split(",") if x]
        answer = dict(answer, explanation="The decision follows from the cited records of this ticket and build: "
                      + ", ".join(f"REF {x}" for x in cited) + ". Check: rerun the test on the build.")
    r = L.assess(json.dumps(answer), w)
    return r["correct"], r["grounded"]


def _field_bases(cs):
    """Base rate of each critical field: most frequent label, or 0.5 for a copied or computed
    value (its designed competitor). REF lists are justification, not critical fields."""
    out = {}
    for key, kind in cs[0].kinds.items():
        if kind == "refs":
            continue
        ys = Counter(c.expected[key] for c in cs)
        out[key] = ys.most_common(1)[0][1] / len(cs) if kind == "decision" else 0.5
    return out


def _family_unit(family, fit, score, full, question_full):
    a, b = cases(family, fit), cases(family, score)
    rows = I.audit(list(a), list(b))
    rows += family_rules(family, a, b)
    if full and family in L.BASES:
        for q in ((False, True) if question_full else (False,)):
            rows += I.full_answer(list(a), list(b), _assess, field_bases=_field_bases(b), question=q)
    return rows


def _pool_unit(base, fit, score, full, question_full):
    a = list(cases(base, fit)) + list(cases(base + "_gap", fit))
    b = list(cases(base, score)) + list(cases(base + "_gap", score))
    for x in a + b:
        x.group = f"{base}+_gap"
    try:
        rows = I.audit(a, b, label_keys=["decision"])
        rows += I.classify(a, b, lambda c: W(c).task.control == "gap", f"{base}+_gap")
        rows += gap_rules(base, a, b)
        if full:
            for q in ((False, True) if question_full else (False,)):
                rows += I.full_answer(a, b, _assess, group=f"{base}+_gap", field_bases=_field_bases(b), question=q)
    finally:
        for x in a + b:
            x.group = W(x).task.family
    return rows


def _run_unit(unit):
    import time
    kind, name, args = unit
    t = time.monotonic()
    rows = dict(family=_family_unit, pool=_pool_unit, sym=lambda f, w: [(f, *x) for x in symmetry_all(f, w)],
                gsym=lambda g, w: gap_symmetry(g, w))[kind](name, *args)
    return rows, time.monotonic() - t


def jobs():
    """Worker processes for the battery: BENCHMANCER_LADDER_JOBS, default the number of CPUs (at
    most one per unit). Units are independent and deterministic, so the rows are the same for any
    number of jobs; only the wall time changes (ladder-11; review of ladder-10, I2)."""
    return max(1, int(os.environ.get("BENCHMANCER_LADDER_JOBS", os.cpu_count() or 1)))


def run_units(units, n_jobs=None, progress=True):
    """Run (kind, name, args) units, serially or in forked worker processes, and return their
    results in the order of ``units``. Prints one progress line per finished unit to stderr."""
    import time
    n_jobs = n_jobs or jobs()
    t0, results = time.monotonic(), [None] * len(units)

    def note(i, secs):
        if progress:
            done = sum(r is not None for r in results)
            print(f"[battery] {done}/{len(units)} {units[i][0]} {units[i][1]}: {secs:.0f}s "
                  f"(elapsed {time.monotonic() - t0:.0f}s)", file=sys.stderr, flush=True)
    if n_jobs == 1 or len(units) == 1:
        for i, u in enumerate(units):
            results[i], secs = _run_unit(u)
            note(i, secs)
        return results
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor, as_completed
    ctx = multiprocessing.get_context("fork")
    with ProcessPoolExecutor(max_workers=min(n_jobs, len(units)), mp_context=ctx) as pool:
        futures = {pool.submit(_run_unit, u): i for i, u in enumerate(units)}
        for fut in as_completed(futures):
            i = futures[fut]
            results[i], secs = fut.result()
            note(i, secs)
    return results


def battery(fit="tuning", score="reserved", full=True, question_full=True, n_jobs=None, progress=False):
    """Every rule family, learner and review rule for every family and _gap pool. Units (one
    family or one pool each) run in worker processes when ``n_jobs`` > 1; the rows are
    concatenated in the fixed order of L.FAMILIES and then L.GAPPED, as in a serial run."""
    units = [("family", f, (fit, score, full, question_full)) for f in L.FAMILIES]
    units += [("pool", b, (fit, score, full, question_full)) for b in L.GAPPED]
    # The slowest units first, so that the pool is not left waiting on one of them at the end.
    order = sorted(range(len(units)), key=lambda i: (units[i][0] != "pool", units[i][1].endswith("_plain"), i))
    done = run_units([units[i] for i in order], n_jobs or 1, progress)
    results = [None] * len(units)
    for j, i in enumerate(order):
        results[i] = done[j]
    return [r for rows in results for r in rows]


def symmetry_rows(which, n_jobs=None, progress=False):
    units = [("sym", f, (which,)) for f in L.FAMILIES] + [("gsym", g, (which,)) for g in L.GAPPED]
    done = run_units(units, n_jobs or 1, progress)
    return ([x for rows in done[:len(L.FAMILIES)] for x in rows],
            [x for rows in done[len(L.FAMILIES):] for x in rows])


def summary(rows):
    """Best rule per group, field and rule family."""
    best = {}
    for r in rows:
        fam = r.rule.split(":")[0]
        key = (r.group, r.field, fam if not fam.startswith("review rule") else r.rule)
        if key not in best or r.score - r.base > best[key].score - best[key].base:
            best[key] = r
    return list(best.values())


# The whole battery takes longer than the CI job's limit (8 minutes, with every other test), so
# it runs when BENCHMANCER_LADDER_BATTERY=1 is set, as every development and reserved run does
# (python3 -m tests.test_ladder_shallow --tuning or --write runs it regardless).
BATTERY = os.environ.get("BENCHMANCER_LADDER_BATTERY") == "1"


@unittest.skipUnless(BATTERY, "the full integrity battery runs with BENCHMANCER_LADDER_BATTERY=1")
class ShallowBatteryTests(unittest.TestCase):
    """Runs on the tuning seeds (fit on half, score on the other half), so that the reserved seeds
    stay unused by development. The reserved scores are in docs/longserve-ladder-integrity.md."""

    @classmethod
    def setUpClass(cls):
        cls.rows = battery("tuning-fit", "tuning-score", question_full=False, n_jobs=jobs())

    def test_every_rule_family_and_review_rule_is_covered(self):
        rules = {r.rule.split(":")[0] for r in self.rows}
        for fam in I.FAMILIES:
            self.assertTrue(any(x.startswith(fam) for x in rules), fam)
        self.assertIn("learned", rules)
        named = {r.rule for r in self.rows if r.rule.startswith("review rule")}
        self.assertGreaterEqual(len(named), 50)
        groups = {r.group for r in self.rows}
        self.assertTrue(set(L.FAMILIES) <= groups | {"chain"})
        for base in L.GAPPED:
            self.assertIn(f"{base}+_gap", groups)
            self.assertTrue(any(r.group == f"{base}+_gap" and r.field == "control vs positive" for r in self.rows))

    def test_no_rule_beats_the_base_rate(self):
        over = [(r.group, r.field, r.rule, round(r.score, 3), round(r.base, 3), r.detail)
                for r in self.rows if gated(r, TUNING_LIMIT) and campaign_row(r)]
        self.assertEqual(over, [])

    def test_gap_controls_are_not_separable_from_positive_cases(self):
        # Every control-vs-positive row is gated, with question overlap too (review of ladder-9, B1).
        for r in self.rows:
            if r.field == "control vs positive":
                self.assertLessEqual(r.score, 0.5 + TUNING_LIMIT, (r.group, r.rule, r.detail))
        bad = [x for base in L.GAPPED for x in gap_symmetry(base, "tuning") if asymmetric(x)]
        self.assertEqual(bad, [])

    def test_full_answers_are_covered(self):
        groups = {r.group for r in self.rows if r.field == "full answer"}
        self.assertEqual(groups, set(L.BASES) | {f"{b}+_gap" for b in L.GAPPED})

    def test_true_values_look_like_their_competitors(self):
        checked, bad = set(), []
        for family in L.FAMILIES:
            for x in symmetry_all(family, "tuning"):
                checked.add((L.Task(family, 1, 50).base, x[0]))
                if not family.endswith("_plain") and asymmetric(x):
                    bad.append((family, *x))
        self.assertEqual(bad, [])
        self.assertTrue({("chain", "pool"), ("conflict", "value"), ("aggregate", "superseded"),
                         ("regression", "commit"), ("continuity", "superseded")} <= checked, checked)


def review_rows(fit="tuning-fit", score="tuning-score", get=None):
    """Every review rule (family_rules and gap_rules) without the learners: fast enough for the
    default suite and CI (review of ladder-8, I2). ``get`` is cases (one depth per seed, as the
    battery) or cases_every_depth."""
    get = get or cases
    rows = []
    for family in L.FAMILIES:
        a, b = get(family, fit), get(family, score)
        rows += family_rules(family, a, b)
        if not family.endswith("_plain") and family in L.BASES:
            keys = [k for k, kind in b[0].kinds.items() if kind == "decision" or
                    (kind == "computed" and len({c.expected[k] for c in b}) <= 6)]
            rows += corroboration_rows(family, a, b, keys)
    for base in L.GAPPED:
        a = list(get(base, fit)) + list(get(base + "_gap", fit))
        b = list(get(base, score)) + list(get(base + "_gap", score))
        for x in a + b:
            x.group = f"{base}+_gap"
        try:
            rows += gap_rules(base, a, b)
            rows += corroboration_rows(f"{base}+_gap", a, b, ["decision"], lambda c: W(c).task.control == "gap")
        finally:
            for x in a + b:
                x.group = W(x).task.family
    return rows


class FastRuleTests(unittest.TestCase):
    """Review of ladder-8, I2: every rule an earlier review reported runs in the default suite and
    in CI: fit on tuning seeds 0-149 and scored on 150-299, every seed at every depth (450 and 450
    cases per group). The learner battery (ShallowBatteryTests) stays opt-in."""

    @classmethod
    def setUpClass(cls):
        cls.rows = review_rows(get=cases_every_depth)

    def test_no_review_rule_beats_the_base_rate(self):
        over = [(r.group, r.field, r.rule, round(r.score, 3), round(r.base, 3)) for r in self.rows
                if gated(r, TUNING_LIMIT) and campaign_row(r)]
        self.assertEqual(over, [])

    def test_every_family_has_review_rules_and_sanity_rows_hold(self):
        groups = {r.group for r in self.rows}
        self.assertTrue(set(L.BASES) <= groups, groups)
        self.assertGreaterEqual(len({r.rule for r in self.rows}), 100)
        for r in self.rows:
            if r.rule.startswith("review rule: sanity") and not r.group.endswith("_plain"):
                self.assertGreaterEqual(r.score, 0.99, (r.group, r.rule))

    def test_the_rules_of_the_review_of_ladder_8_are_present(self):
        rules = " | ".join(r.rule for r in self.rows)
        for needle in ("B1 rule 1", "B1 rule 2", "smaller correction replacing", "2-hop reader",
                       "degree reader: FAILS iff a direct dependent of the target",
                       "degree reader: FAILS iff a direct dependent of the sibling", "sibling's runtime tree size",
                       "build with the fewest records"):
            self.assertIn(needle, rules)


    def test_the_rules_of_the_review_of_ladder_9_are_present_and_at_base(self):
        rows = [r for r in self.rows if r.group == "conflict+_gap" and "review of ladder-9, B1" in r.rule]
        self.assertGreaterEqual(len(rows), 6)
        for r in rows:
            self.assertLessEqual(r.score, r.base + TUNING_LIMIT, r.rule)
        sanity = [r for r in self.rows if r.group == "conflict+_gap" and "no production queue_depth record" in r.rule]
        self.assertEqual([r.score for r in sanity], [1.0])

    def test_the_rules_of_the_review_of_ladder_10_are_present_and_at_base(self):
        # B1 (conflict_gap) and B2 (consolidate_gap): whether another record repeats the asked
        # build's value; I1: a corroboration stump for every decision field of every family and
        # for control vs positive of every _gap pool.
        for group, needle in (("conflict+_gap", "review of ladder-10, B1"),
                              ("consolidate+_gap", "review of ladder-10, B2")):
            rows = [r for r in self.rows if r.group == group and needle in r.rule]
            self.assertEqual(len(rows), 2, group)
            for r in rows:
                self.assertLessEqual(r.score, r.base + TUNING_LIMIT, (group, r.rule, r.score, r.base))
        full = [r for r in self.rows if r.field == "full answer" and "review of ladder-10" in r.rule]
        self.assertEqual(len(full), 4)
        for r in full:
            self.assertLessEqual(r.score, r.base + TUNING_LIMIT, (r.group, r.rule, r.score, r.base))
        corr = {(r.group, r.field) for r in self.rows if "corroboration stump" in r.rule}
        for family in L.BASES:
            kinds = case(L.world(L.Task(family, 0, 50))).kinds.values()
            if "decision" in kinds:
                self.assertTrue(any(g == family for g, _ in corr), family)
        for base in L.GAPPED:
            self.assertIn((f"{base}+_gap", "control vs positive"), corr)

    def test_the_asked_value_is_repeated_alike_in_gap_and_positive(self):
        # Review of ladder-10, B1 and B2: the asked build's value is repeated by the same number of
        # other records in both variants (conflict: exactly one of the manual and the reports;
        # consolidate: the other raw log of that value and k reports).
        for seed in range(60):
            for base, fn in (("conflict", _conflict_repeated), ("consolidate", _consolidate_repeated)):
                pos = case(L.world(L.Task(base, seed, DEPTHS[seed % 3])))
                gap = case(L.world(L.Task(base + "_gap", seed, DEPTHS[seed % 3])))
                self.assertTrue(fn(pos) and fn(gap), (base, seed))
                # Every corroboration feature, not only these rules, is the same in both variants.
                self.assertEqual(I.corroboration_features(pos), I.corroboration_features(gap), (base, seed))

    def test_projections_of_the_asked_build_match_between_gap_and_positive(self):
        # Review of ladder-9, B1: the asked build's records name the component twice and no other
        # component, with one production and one staging record and one queue_depth and one
        # queue_limit record, in both variants.
        for seed in range(30):
            for family in ("conflict", "conflict_gap"):
                c = case(L.world(L.Task(family, seed, DEPTHS[seed % 3])))
                f = I.projection_features(c)
                self.assertEqual((f["proj:q1:n"], f["proj:q0q1:n"], f["proj:q1:tok:production"],
                                  f["proj:q1:tok:staging"], f["proj:q1:tok:queue_depth"], f["proj:q1:tok:queue_limit"],
                                  f["proj:q1:coq"], f["proj:q1:co:<svc>"]), (2, 2, 1, 1, 1, 1, 1, 0), (family, seed))


class SeedTests(unittest.TestCase):
    def test_seed_sets_are_recorded_disjoint_and_the_freeze_is_a_candidate(self):
        import json
        record = json.loads((ROOT / "examples/ls03/ls03-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["integrity_seeds"], {k: list(v) for k, v in L.INTEGRITY_SEEDS.items()})
        self.assertTrue(record["status"].startswith("candidate: pending an independent review"))
        sets = L.INTEGRITY_SEEDS
        plan = set(L.seeds("eval", L.SEEDS_PER_CELL)) | set(L.seeds("pilot", 1)) | set(L.seeds("certification", 30))
        for name, (lo, hi) in sets.items():
            self.assertFalse({s for s in plan if lo <= s < hi}, name)
            for other, (lo2, hi2) in sets.items():
                if other != name:
                    self.assertTrue(hi <= lo2 or hi2 <= lo, (name, other))
        self.assertEqual(set(seeds("tuning-fit")) | set(seeds("tuning-score")), set(range(*sets["tuning"])))
        report = REPORT.read_text(encoding="utf-8")
        self.assertIn(f"(`{L.VERSION}`)", report)
        self.assertIn(str(L.INTEGRITY_SEEDS["reserved"]), report)


class CampaignRuleTests(unittest.TestCase):
    """The operator's cap on review rounds (2027-01-02): the campaign rule is recorded verbatim in the
    freeze record, the rubric and the docs, and experimental families have no wave in the plans."""

    def test_campaign_rule_is_recorded_and_experimental_families_are_out_of_the_plans(self):
        import json
        rule = ("If the ladder-11 review finds a blocker, the affected variant or family (according to the real "
                "scope of the problem) is excluded from the initial campaign, keeps its implementation as "
                "experimental, is documented as a limitation, and contributes nothing to certification scores. "
                "No ladder-12 in this phase.")
        self.assertEqual(L.CAMPAIGN_RULE, rule)
        record = json.loads((ROOT / "examples/ls03/ls03-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["campaign_rule"], rule)
        self.assertEqual(record["experimental"], list(L.EXPERIMENTAL))
        self.assertEqual(json.loads(L.RUBRIC_PATH.read_text(encoding="utf-8"))["campaign_rule"], rule)
        for doc in ("docs/longserve-ladder.md", "docs/longserve-ladder-campaign.md", "CHANGELOG.md"):
            self.assertIn(rule, (ROOT / doc).read_text(encoding="utf-8").replace("\n", " "), doc)
        experimental = set(L.EXPERIMENTAL)
        for plan in (L.pilot_plan(), L.evaluation_plan()):
            self.assertFalse({re.sub(r"_(plain|gap)$", "", w["family"]) for w in plan} & experimental)
        self.assertFalse({re.sub(r"_(plain|gap)$", "", c["family"]) for c in L.cells()} & experimental)
        self.assertFalse({c.get("family") or c["a"].get("family") for c in L.contrasts()} & experimental)
        self.assertEqual(set(record["campaign_families"]), set(L.CAMPAIGN_FAMILIES))


class IdPatternTests(unittest.TestCase):
    """Review of ladder-6, B1 and M5: an orphan pool and a replacement component drawn with the
    pattern of the true one were "pattern twins" that singled it out. Since ladder-7 every
    identifier of one kind in a case shares a single pattern, in every family and control."""

    def test_no_identifier_has_a_pattern_twin(self):
        for family in L.FAMILIES:
            for seed in range(60):
                for cf in (False, True):
                    if cf and family not in L.BASES:
                        continue
                    w = L.world(L.Task(family, seed, DEPTHS[seed % 3]), counterfactual=cf)
                    texts = [r["text"] for r in w.rows] + [w.question]
                    ids = {x for t in texts for x in I._IDS.findall(t) if not x.startswith(("T-", "D-", "r"))}
                    kinds = defaultdict(set)
                    for x in ids:
                        kinds[I.shape(x)].add(I.id_pattern(x))
                    self.assertTrue(all(len(p) == 1 for p in kinds.values()), (family, seed, cf, dict(kinds)))

    def test_pattern_features_see_twins(self):
        twin = I.Case(records=("pool registry / pool pool-1a2b3c / owner=team-aaaaaa",
                               "pool registry / pool pool-4d5e6f / owner=team-bbbbbb",
                               "pool registry / pool pool-abc123 / owner=team-cccccc"), question="q", expected={},
                      kinds={})
        f = I.features(twin)
        self.assertEqual((f["idpat:<pool>:patterns"], f["idpat:<pool>:twins"], f["idpat:<pool>:maxgroup"]), (2, 2, 2))
        self.assertEqual(I.id_twins(twin.records)["pool-abc123"], 0)
        self.assertEqual(I.family_of("idpat:<pool>:twins"), "id pattern")


class StructuralFamilyTests(unittest.TestCase):
    """Review of ladder-7: record-header multisets (B1, I1), naive aggregation readings (B2) and
    graph shape (I2) are measured as families, not only as the rules a review happened to try."""

    def test_header_multisets_see_a_duplicated_header(self):
        dup = I.Case(records=("T-AAAAAAAA / runtime dump / production build-111111 / svc-aaaaaa queue_depth=1",
                              "T-AAAAAAAA / runtime dump / production build-111111 / svc-aaaaaa queue_depth=2",
                              "T-AAAAAAAA / runtime dump / staging build-222222 / svc-aaaaaa queue_depth=3"),
                     question="q", expected={}, kinds={})
        f, per = I.header_structure(dup)
        self.assertEqual(f["hdr:runtime dump#7:2.0+2.1:dup"], 1)
        self.assertEqual(f["hdr:*:<build>:2"], 1)
        self.assertEqual([p["hdrid:<build>"] for p in per], [2, 2, 1])
        self.assertEqual(I.family_of("hdr:*:field:dup"), "record headers")
        self.assertEqual(I.value_family("hdrid:<build>"), "record headers")

    def test_graph_features_read_every_chain(self):
        g = I.Case(records=("T-AAAAAAAA / component cmp-aaaaaa / runtime deps: cmp-bbbbbb",
                            "T-AAAAAAAA / component cmp-cccccc / runtime deps: cmp-aaaaaa / dev-only deps: cmp-dddddd",
                            "T-AAAAAAAA / component cmp-eeeeee / runtime deps: cmp-dddddd"),
                   question="q", expected={}, kinds={})
        f, per = I.graph_structure(g)
        self.assertEqual((f["graph:runtime deps:ncomp"], f["graph:runtime deps:path:0"],
                          f["graph:runtime deps:path:1"]), (2, 2, 1))
        self.assertEqual(f["graph:*:ncomp"], 1)
        self.assertEqual(per["cmp-cccccc"]["g:runtime deps:down"], 2)
        self.assertEqual(I.family_of("graph:*:ncomp"), "graph")

    def test_readings_cover_the_reviewers_readings_and_the_intended_one(self):
        c = cases("aggregate", "tuning")[0]
        r = I.readings(c)
        self.assertEqual(len(r), 3 * (16 + 2) * len(I.REDUCTIONS))
        intended = [k for k, (total, *_) in r.items() if total == c.expected["total"]]
        self.assertTrue(any("release node report fix named" in k and "debug node report fix ignore" in k
                            and "/ release node report /" in k for k in intended))
        self.assertTrue(any(k.startswith("all / release node report / debug node report fix ignore,release node "
                                         "report fix add / min") for k in r))
        self.assertEqual(I.readings(cases("chain", "tuning")[0]), {})
        # Ladder-9 (review of ladder-8, B1): comparisons between the corrections, median and k-th
        # selections, and the node of each correction.
        self.assertTrue(any("debug node report fix smaller,release node report fix smaller / sum" in k for k in r))
        self.assertTrue(any("debug node report fix larger,release node report fix larger / sum" in k for k in r))
        total, sel, _, reports = next(v for v in r.values() if v[3])
        self.assertTrue({"argmax", "argmin", "median", "rank0", "rank1"} <= set(sel))
        preds = I._reading_predictions(c)
        self.assertIn(("corrections", "release node report of the smaller correction node"), preds)
        self.assertTrue(any(k[1] == "median report" for k in preds))

    def test_reading_rows_exclude_the_intended_reading_from_the_gate(self):
        a, b = list(cases("aggregate", "tuning-fit")), list(cases("aggregate", "tuning-score"))
        rows = I.reading_rows(a, b)
        sanity = [r for r in rows if "sanity" in r.rule]
        self.assertTrue(sanity and all(r.score == 1.0 for r in sanity))
        naive = [r for r in rows if r.field in ("total", "superseded") and "sanity" not in r.rule]
        self.assertEqual(len(naive), 4)
        self.assertEqual([r for r in naive if gated(r, TUNING_LIMIT)], [])


    def test_traversal_features_count_hops_from_the_named_ids(self):
        g = I.Case(records=("T-AAAAAAAA / component cmp-aaaaaa / runtime deps: cmp-a0a0a0",
                            "T-AAAAAAAA / component cmp-bbbbbb / runtime deps: cmp-aaaaaa",
                            "T-AAAAAAAA / component cmp-cccccc / runtime deps: cmp-bbbbbb",
                            "T-AAAAAAAA / component cmp-dddddd / runtime deps: cmp-aaaaaa"),
                   question="cmp-a0a0a0 is down. Does cmp-cccccc fail?", expected={}, kinds={})
        f = I.traversal_features(g)
        self.assertEqual((f["trav:runtime deps:q0:down1"], f["trav:runtime deps:q0:down2"],
                          f["trav:runtime deps:q0:down1in:0"]), (1, 3, 2))
        self.assertEqual((f["trav:runtime deps:q1:up1"], f["trav:runtime deps:q1:up2"]), (1, 2))
        self.assertEqual(I.family_of("trav:*:q0:in"), "traversal")
        # Traversal and projection are gated everywhere since ladder-10 (review of ladder-9, B1),
        # so they stay in the question-blind feature set of the learners.
        self.assertIn("trav:*:q0:in", I.no_question(I.features(g)))
        self.assertIn("proj:q0:n", I.no_question(I.features(g)))
        self.assertEqual(I.family_of("proj:q0:n"), "projection")
        self.assertNotIn("qrec", I.no_question(I.features(g)))

    def test_node_candidates_carry_value_ranks(self):
        agg = I.Case(records=("T-AAAAAAAA / release node report / node-aaaaaa / used_mib=300",
                              "T-AAAAAAAA / release node report / node-bbbbbb / used_mib=500",
                              "T-AAAAAAAA / release node report / node-cccccc / used_mib=400",
                              "T-AAAAAAAA / correction / node-aaaaaa / used_mib=450 / supersedes the release node "
                              "report of node-aaaaaa"),
                     question="q", expected=dict(node="node-cccccc"), kinds=dict(node="fact"),
                     refs=("1", "2", "3", "4"))
        cands = {c: f for c, _, f in I.candidates(agg, "node")}
        self.assertEqual(cands["node-cccccc"]["vmid:release node report:used_mib"], 1)
        self.assertEqual(cands["node-bbbbbb"]["vrank:release node report:used_mib"], 1.0)
        self.assertEqual(cands["node-aaaaaa"]["vcross:correction>release node report:used_mib"], 2 / 3)
        self.assertEqual(I.value_family("vcross:correction>release node report:used_mib"), "magnitude")


class ReferenceSolverTests(unittest.TestCase):
    """The reference solver of test_ladder.py follows the intended reasoning on the rendered
    records only (never the world object), and asserts a unique match at every lookup, so a
    case with two defensible answers raises instead of passing."""

    def test_reference_solver_is_exact_on_every_family_and_variant(self):
        import json
        from tests.test_ladder import solve
        for family in L.FAMILIES:
            for seed in range(60):
                for depth in DEPTHS:
                    for lang in ("en", "es"):
                        task = L.Task(family, seed, depth, lang, "pilot" if seed % 2 else "eval")
                        r = L.assess(json.dumps(solve(task)), task)
                        self.assertTrue(r["strict"] and r["correct"] and r["grounded"], (task, r))


class CounterfactualTests(unittest.TestCase):
    """Paired worlds that differ only in the decisive record: same draws, REFs, positions and
    question; one record and one of its " / " fields change (two adjacent fields in impact), and so
    does the expected answer."""

    def test_pairs_change_only_the_decisive_field_and_the_answer(self):
        from tests.test_ladder import solve
        changed = Counter()
        for base in L.BASES:
            for seed in range(100):
                for depth in DEPTHS:
                    task = L.Task(base, seed, depth, "es" if seed % 3 == 0 else "en")
                    a, b = L.world(task), L.world(task, counterfactual=True)
                    self.assertEqual((a.prefix, a.question, a.kinds), (b.prefix, b.question, b.kinds))
                    self.assertEqual([(p, r) for p, r, _ in a.records], [(p, r) for p, r, _ in b.records])
                    diff = I.pair_diff(case(a), case(b))
                    self.assertEqual(len(diff), 1, (task, diff))
                    # impact states both dependency fields, and its counterfactual moves the
                    # dependency from runtime to removed: two adjacent fields swap their values
                    # (review of ladder-9, NIT). Every other family changes one field.
                    self.assertIn(len(diff[0][1]), (1, 2) if base == "impact" else (1,), (task, diff))
                    decided = [k for k, kind in a.kinds.items() if kind in ("decision", "fact", "computed", "names")]
                    self.assertNotEqual([a.expected[k] for k in decided], [b.expected[k] for k in decided], task)
                    answer = solve(task, counterfactual=True)
                    self.assertEqual({k: answer[k] for k in b.expected}, b.expected, task)
                    changed[base] += 1
        self.assertEqual(set(changed), set(L.BASES))
        with self.assertRaises(ValueError):
            L.world(L.Task("chain_gap", 1, 50), counterfactual=True)

    def test_rendered_prompts_differ_only_in_the_decisive_record(self):
        """The whole rendered prompt (system, background filler, records, question) of a pair is
        identical except for one line, the decisive record's, with the word codec; ids and
        wordings swapped by a counterfactual have the same letter, digit and space runs, so the
        filler does not move. With a server tokenizer two different ids or numbers can still
        differ by a few tokens, and the filler by as many (documented limitation)."""
        import tempfile
        from benchmancer import longcases as lc
        from tests.test_longcases import fixtures
        with tempfile.TemporaryDirectory() as tmp:
            corpus = fixtures(Path(tmp) / "corpus")
            scope = L._RENDER.__globals__
            original = scope["scenario"]

            def render(task, cf):
                scope["scenario"] = lambda t, facts=None: (lambda w: (w.prefix, w.records, "", w.question,
                                                                     w.expected))(L.world(t, counterfactual=cf))
                try:
                    item = lc.Renderer.prepare(L.Renderer(corpus, L.WordCodec()), task, 8192, 512)
                finally:
                    scope["scenario"] = original
                return "\n".join(m["content"] for m in item.messages)

            for base in L.BASES:
                for seed in range(10):
                    for depth in DEPTHS:
                        task = L.Task(base, seed, depth)
                        a, b = render(task, False), render(task, True)
                        removed, added = I.text_diff(a, b)
                        self.assertEqual((len(removed), len(added)), (1, 1), (task, removed, added))
                        rows = {r["ref"]: r["text"] for r in L.world(task).rows}
                        (changed,), = [[ref for ref in rows if rows[ref] in removed[0]]]
                        self.assertIn(rows[changed], removed[0])
                        codec = L.WordCodec()
                        self.assertEqual(len(codec.text(a)), len(codec.text(b)), task)


JUSTIFICATION = ("evidence", "accepted", "rejected")


def gated(r, margin=I.LIMIT):
    """Rows that invalidate a main task when over base + margin: critical fields (decisions,
    copied or computed values, labels), full answers and control-vs-positive splits of base
    families and of _gap pooled with them, for every rule family (traversal, projection and
    corroboration included; experimental families are filtered by campaign_row, not here). Reported, not gated: _plain (it removes the decoys by design, so shallow rules are
    expected to solve it), sanity rows (the intended reasoning), question-overlap rows of a copied
    value (retrieving the records the question names is the intended retrieval; decisions, labels,
    full answers and control vs positive are gated with question overlap too, review of ladder-9,
    B1), fields that are no longer asked (kept as regression rows) and the REF lists evidence,
    accepted and rejected (justification; covered by the grounded full answer)."""
    if r.group.endswith("_plain") or r.field in JUSTIFICATION or r.field.endswith("(not asked)"):
        return False
    if r.rule.startswith("review rule: sanity") or ": sanity" in r.rule:
        return False
    if r.rule.startswith(I.QUESTION) and field_kind(r.group, r.field) in I.RETRIEVED:
        return False
    return r.over_by(margin)


# Criterion projections (ladder-10): one-dimensional projections of the asked entity's records
# that are the rule the question states, not a proxy for it. The audit of the review of ladder-9
# (B1) found two, and no design within ten records removes them without changing the rule:
#   claims: the question defines UNSUPPORTED as "no measurement of <build>", so whether the
#     summary's build has a measurement of a metric tells UNSUPPORTED from the other labels
#     (about 0.62 per claim against a base of about 0.38: UNSUPPORTED is exact and SUPPORTED vs
#     CONTRADICTED a coin flip); telling those two apart needs the value;
#   consolidate (+_gap): the question says the raw log with area=performance outranks the
#     reports and area=startup is informational; the asked build has one raw log, so its area is
#     that rule applied to the one record the question points to.
# They are left out of the projection features (integrity.CRITERION_PROJECTIONS) and scored by
# the sanity rows "criterion projection" instead. Every other projection is gated.
I.CRITERION_PROJECTIONS.update(
    claims=re.compile(r"proj:q\d+:tok:(?:" + "|".join(m for m, _, _ in L.METRICS) + ")"),
    consolidate=re.compile(r"proj:q\d+:tok:(?:performance|startup)"))


@lru_cache(maxsize=None)
def field_kind(group, field):
    """The answer kind of a field (fact, names, refs, decision, computed), or None for rows that
    are not a field of the answer (full answer, control vs positive)."""
    family = group.split("+")[0]
    return case(L.world(L.Task(family, 0, 50))).kinds.get(field) if family in L.FAMILIES else None


SEED_SETS = (
    ("tuning", "0-299", "development of every protocol; fit for the battery", "tuning only, never validation"),
    ("burned_500k", "500000-500299", "ladder-5 reserved set 1, scored once; flagged aggregate", "burned"),
    ("burned_600k", "600000-600299", "ladder-5 reserved set 2, scored once", "burned"),
    ("burned_700k", "700000-701199", "ladder-5 independent review (reviewer's fresh seeds)", "burned"),
    ("burned_900k", "900000-900599", "ladder-6 reserved set, scored once", "burned"),
    ("burned_review6", "40000000-44001499", "ladder-6 independent review (reviewer's analysis seeds)", "burned; never used"),
    ("burned_910k", "910000-910599", "ladder-7 reserved set, scored once", "burned"),
    ("burned_review7", "50000000-50713500", "ladder-7 independent review (reviewer's analysis seeds)",
     "burned; never used"),
    ("burned_design8", "80000000-80099999", "checks of the ladder-8 aggregate tilt while it was designed",
     "burned; never used for validation"),
    ("burned_adversarial8", "81000000-81000599", "ladder-8 adversarial solvers (question-blind, graded by assess)",
     "burned; reported in the ladder-8 PR, never tuned on"),
    ("burned_920k", "920000-920599", "ladder-8 reserved set, scored once", "burned"),
    ("burned_review8", "60000000-65000150", "ladder-8 independent review (reviewer's analysis seeds)",
     "burned; never used"),
    ("burned_adversarial9", "82000000-82000599", "ladder-9 adversarial solvers (tests/test_ladder_adversarial.py)",
     "burned; reported in the ladder-9 PR, never tuned on"),
    ("burned_930k", "930000-930599", "ladder-9 reserved set, scored once", "burned"),
    ("burned_review9", "70000000-71100899", "ladder-9 independent review (reviewer's analysis seeds)",
     "burned; never used"),
    ("burned_adversarial10", "83000000-83000599", "ladder-10 adversarial solvers (tests/test_ladder_adversarial.py)",
     "burned; reported in the ladder-10 PR, never tuned on"),
    ("burned_940k", "940000-940599", "ladder-10 reserved set, scored once", "burned"),
    ("burned_review10", "75000000-75007999", "ladder-10 independent review (reviewer's analysis seeds)",
     "burned; never used"),
    ("adversarial11", "84000000-84000599", "ladder-11 adversarial solvers (tests/test_ladder_adversarial.py)",
     "reported in the PR; never tuned on"),
    ("burned_diagnostic11", "85000000-85000899", "ladder-11 diagnostic of the conflict value boosted ranker "
     "(tuning gate run 1)", "burned; never used for validation or tuning"),
    ("reserved", "950000-950599", "ladder-11 reserved set, scored once for this report", "validation of ladder-11"),
)


# Review of ladder-8, M3: the inputs of a run are hashed before and after it, and the report
# records both (a run aborts if they differ).
INPUTS = ("benchmancer/ladder.py", "benchmancer/integrity.py", "benchmancer/ladder_review.py",
          f"benchmancer/{L.RUBRIC_PATH.name}", "benchmancer/ladder-review-v9.json", "tests/test_ladder_shallow.py",
          "tests/test_ladder_adversarial.py", "examples/ls03/ls03-freeze.json")
TUNING_REPORT = ROOT / "docs" / "longserve-ladder-tuning.md"


def campaign_row(r):
    """False for rows of an experimental family (L.EXPERIMENTAL: excluded from the initial campaign
    under L.CAMPAIGN_RULE). Their rows are still computed, gated and reported, in a section of
    their own; they only do not block the campaign families."""
    return re.sub(r"(_plain|_gap)$", "", r.group.split("+")[0]) not in L.EXPERIMENTAL


def tuning_report(rows, over, bad_sym, bad_gsym, hashes, elapsed):
    """The record of a `--tuning --write` run (ladder-11; review of ladder-10, I2)."""
    before, after = hashes
    blocking = [r for r in over if campaign_row(r)]
    experimental = [r for r in over if not campaign_row(r)]
    gated_rows = [r for r in rows if gated(r, -1.0) and campaign_row(r)]   # every row the gate applies to
    lines = [f"# LS-03 tuning gate (`{L.VERSION}`)", "",
             "Generated by `python3 -m tests.test_ladder_shallow --tuning --write` on the frozen code: fit on tuning "
             "seeds 0-149, scored on 150-299, every seed at every depth (5, 50, 95), gate base + 0.08 as declared in "
             "the rubric's integrity_gates. The inputs are hashed before and after the run; the run aborts if any "
             "differs. Units run in parallel worker processes (BENCHMANCER_LADDER_JOBS); the rows do not depend on "
             "the number of jobs.", "",
             f"- Rows: {len(rows)}; gated rows of campaign families: {len(gated_rows)}.",
             f"- Over the gate, campaign families: {len(blocking)}.",
             f"- Over the gate, experimental families ({', '.join(L.EXPERIMENTAL)}; excluded from the campaign): "
             f"{len(experimental)}.",
             f"- Symmetry statistics flagged: {len(bad_sym)}; _gap vs positive flagged: {len(bad_gsym)}.",
             f"- Wall time: {elapsed / 60:.1f} minutes with {jobs()} jobs.", "",
             "## Inputs (SHA-256 before and after the run)", "", "| File | Before | After |", "|---|---|---|"]
    lines += [f"| `{k}` | `{before[k]}` | `{after[k]}` |" for k in before]
    lines += ["", "## Over the gate, campaign families", "", I.table(blocking) if blocking else "None.", "",
              "## Over the gate, experimental families", "", I.table(experimental) if experimental else "None.", "",
              "## Full answers", "", I.table([r for r in rows if r.field == "full answer"]), "",
              "## Best rule per field and rule family", "",
              I.table(sorted(summary(rows), key=lambda r: (r.group, r.field, r.rule))), ""]
    return "\n".join(lines)


def input_hashes():
    import hashlib
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in INPUTS}


def report(rows, sym, gsym, fit, score, hashes=None):
    named = sorted({(r.group.split("+")[0].replace("_plain", "").replace("_gap", ""), r.rule)
                    for r in rows if r.rule.startswith("review rule")})
    full = [r for r in rows if r.field == "full answer"]
    lines = [f"# LS-03 integrity report (`{L.VERSION}`)", "",
             f"Generated by `python3 -m tests.test_ladder_shallow --write`. Rules and learners are fitted on the "
             f"{fit} seeds and scored on the {score} seeds {L.INTEGRITY_SEEDS.get(score, '')}, depths 5, 50 and 95. "
             "Score is the share of seeds solved (or expected accuracy for uniform picks), 95% CI is the "
             "Wilson interval, base is the base rate of the field (most frequent label, or 0.5 for a copied "
             "value with a designed competitor, see docs/longserve-ladder.md), chance is one over the number "
             "of labels or candidates (n/a for exact REF lists, full answers and readings, which have none). "
             "The structural families (record headers, graph, aggregation readings; ladder-8), traversal and "
             "value ranks (ladder-9), projections (ladder-10) and corroboration (ladder-11) are described in "
             "docs/longserve-ladder.md. The "
             "gate is base + 0.15 on this set (base + 0.08 on the tuning seeds, every seed at every depth, as "
             "declared in the rubric's integrity_gates); passing it is not proof that no shortcut exists.", "",
             "Rows of `_plain` groups are reported and not gated: `_plain` removes the decoys by design. "
             "Rows of base families and of `<family>+_gap` (the control pooled with its positive cases) are "
             "gated, for every rule family, traversal, projection and corroboration included. Question-overlap rows are "
             "exempt only on copied values (value retrieval); their decisions, labels, full answers and "
             "control vs positive are gated. The two criterion projections (claims, consolidate) are left "
             "out of the features and scored by sanity rows. `sanity` rows measure the intended reasoning. "
             f"Experimental families ({', '.join(L.EXPERIMENTAL)}), excluded from the initial campaign under the "
             "campaign rule, are gated and reported in a section of their own and do not block the others.", "",
             f"Review rules ported from earlier reviews: {len(named)} distinct (family, rule) pairs.", ""]
    if hashes:
        before, after = hashes
        lines += ["## Inputs (SHA-256 before and after the run)", "", "| File | Before | After |", "|---|---|---|"]
        lines += [f"| `{k}` | `{before[k]}` | `{after[k]}` |" for k in before]
        lines += [""]
    lines += ["## Seed sets", "", "| Set | Seeds | Use | Status |", "|---|---|---|---|"]
    lines += [f"| `{a}` | {b} | {c} | {d} |" for a, b, c, d in SEED_SETS]
    lines += ["", "## Over the gate", ""]
    over = [r for r in rows if gated(r) and campaign_row(r)]
    experimental = [r for r in rows if gated(r) and not campaign_row(r)]
    lines += [I.table(over) if over else "None.", "",
              f"## Over the gate in experimental families ({', '.join(L.EXPERIMENTAL)}; excluded from the campaign)",
              "", I.table(experimental) if experimental else "None.", "",
              "## Full answers (best shortcut predictor per field)", "",
              I.table(full), "", "## Best rule per field and rule family", "",
              I.table(sorted(summary(rows), key=lambda r: (r.group, r.field, r.rule))), "",
              "## Symmetry (true value vs designed competitors, pooled and per depth)", "",
              "| Family | Field | Feature | Statistic | Value | n |", "|---|---|---|---|---|---|"]
    lines += [f"| `{f}` | {k} | {feat} | {stat} | {v:.3f} | {n} |" for f, k, feat, stat, v, n in sym]
    worst = sorted(gsym, key=lambda x: -abs(x[3] - 0.5))[:60]
    lines += ["", "## _gap vs positive on frequency and count features (largest 60 effects)", "",
              "| Group | Feature | Statistic | Value | n |", "|---|---|---|---|---|"]
    lines += [f"| `{g}` | {feat} | {stat} | {v:.3f} | {n} |" for g, feat, stat, v, n in worst]
    lines += ["", "## Every rule", "", I.table(rows), ""]
    return "\n".join(lines)


def projection_audit(which="tuning-score"):
    """Audit of the review of ladder-9, B1 (and of ladder-10, I1): the best single-threshold stump
    over the traversal, projection and corroboration features (post hoc, on the scored cases themselves), for every decision field of
    every base family and for control vs positive of every _gap pooled with its positive cases.
    [(group, field, best accuracy, base, feature, threshold)]."""
    def best(rows):
        n = len(rows)
        top = (max(Counter(y for _, y in rows).values()) / n, None, None)
        for k in sorted({k for f, _ in rows for k in f}):
            for th in sorted({f.get(k, 0) for f, _ in rows})[1:]:
                lo = Counter(y for f, y in rows if f.get(k, 0) < th)
                hi = Counter(y for f, y in rows if f.get(k, 0) >= th)
                acc = (max(lo.values(), default=0) + max(hi.values(), default=0)) / n
                if acc > top[0]:
                    top = (acc, k, th)
        return top

    def feats(cs):
        return [{k: v for k, v in I.features(c).items() if k.startswith(("proj:", "trav:", "corr:"))} for c in cs]

    out = []
    for family in L.BASES:
        cs = list(cases_every_depth(family, which))
        fs = feats(cs)
        for key, kind in cs[0].kinds.items():
            if kind == "decision":
                rows = [(f, c.expected[key]) for f, c in zip(fs, cs)]
                acc, k, th = best(rows)
                out.append((family, key, acc, max(Counter(y for _, y in rows).values()) / len(rows), k, th))
        if family in L.GAPPED:
            rows = [(f, False) for f in fs] + [(f, True) for f in feats(cases_every_depth(family + "_gap", which))]
            acc, k, th = best(rows)
            out.append((f"{family}+_gap", "control vs positive", acc, 0.5, k, th))
    return out


if __name__ == "__main__":
    if "--audit" in sys.argv:
        print("| Group | Field | Best stump | Base | Feature | Threshold |")
        print("|---|---|---|---|---|---|")
        for g, k, acc, base, feat, th in projection_audit():
            print(f"| `{g}` | {k} | {acc:.3f} | {base:.3f} | {feat} | {th} |")
        sys.exit(0)
    import time
    t0 = time.monotonic()
    tuning = "--tuning" in sys.argv
    fit, score = ("tuning-fit", "tuning-score") if tuning else ("tuning", "reserved")
    which = "tuning" if tuning else score
    before = input_hashes()
    print("inputs before:", before, flush=True)
    print(f"battery: fit {fit}, score {score}, {jobs()} jobs (BENCHMANCER_LADDER_JOBS); progress on stderr. "
          "Expected wall time: see docs/longserve-ladder-tuning.md (measured on 24 cores); a serial run "
          "(BENCHMANCER_LADDER_JOBS=1) takes several times longer", flush=True)
    rows = battery(fit, score, n_jobs=jobs(), progress=True)
    sym, gsym = symmetry_rows(which, n_jobs=jobs(), progress=True)
    margin = TUNING_LIMIT if tuning else I.LIMIT
    over = [r for r in rows if gated(r, margin)]
    blocking = [r for r in over if campaign_row(r)]
    print(I.table(sorted([r for r in summary(rows) if not r.group.endswith("_plain")],
                         key=lambda r: (r.score - r.base), reverse=True)[:40]))
    print(I.table([r for r in rows if r.field == "full answer"]))
    print("over the gate (campaign families):",
          [(r.group, r.field, r.rule, round(r.score, 3), round(r.base, 3), r.detail) for r in blocking])
    print("over the gate (experimental families, excluded from the campaign):",
          len([r for r in over if not campaign_row(r)]))
    bad_sym = [x for x in sym if not x[0].endswith("_plain") and asymmetric(x[1:])]
    bad_gsym = [x for x in gsym if asymmetric(x)]
    print("asymmetric:", bad_sym)
    print("gap asymmetric:", bad_gsym)
    print("worst symmetry:", sorted([x for x in sym if not x[0].endswith("_plain")],
                                    key=lambda x: -(x[4] if x[3].startswith("largest") else abs(x[4] - 0.5)))[:10])
    print("worst gap symmetry:", sorted(gsym, key=lambda x: -abs(x[3] - 0.5))[:10])
    after = input_hashes()
    print("inputs after:", after)
    elapsed = time.monotonic() - t0
    print(f"wall time: {elapsed / 60:.1f} minutes with {jobs()} jobs")
    if after != before:
        sys.exit("inputs changed during the run: " + ", ".join(k for k in before if before[k] != after[k]))
    if "--write" in sys.argv:
        if tuning:
            TUNING_REPORT.write_text(tuning_report(rows, over, bad_sym, bad_gsym, (before, after), elapsed),
                                     encoding="utf-8")
        else:
            REPORT.write_text(report(rows, sym, gsym, fit, score, (before, after)), encoding="utf-8")
    sys.exit(1 if blocking or bad_sym or bad_gsym else 0)
