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

    python3 -m tests.test_ladder_shallow            # print the summary and write the full report
    python3 -m tests.test_ladder_shallow --tuning   # development: fit on half the tuning seeds
"""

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
SYMMETRY_LIMIT = 0.1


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
    return tuple(case(L.world(L.Task(family, s, DEPTHS[s % 3]))) for s in seeds(which))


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
    @rule("aggregate", "max_node", f"node of the {_k}. smallest value")
    def _(c, k=_k):
        v = sorted(_agg(c))
        return len(v) >= k and v[k - 1][1] == c.expected["max_node"]


@rule("aggregate", "max_node", "node of the largest release value (correction ignored)")
def _(c):
    return max(x for x in _agg(c) if x[3] == "release node report")[1] == c.expected["max_node"]


@rule("aggregate", "max_node", "node of the largest value of any record")
def _(c):
    return max(_agg(c))[1] == c.expected["max_node"]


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


@rule("aggregate", "max_node", "node of the n. smallest value (n release reports)")
def _(c):
    return sorted(_agg(c))[_n(c) - 1][1] == c.expected["max_node"]


@rule("aggregate", "evidence", "REFs of the n smallest values")
def _(c):
    return L.refs(*[r for _, _, r, _ in sorted(_agg(c))[:_n(c)]]) == c.expected["evidence"]


@rule("aggregate", "all", "every field by dropping the largest values")
def _(c):
    v, n = sorted(_agg(c)), _n(c)
    rel = [x for x in v if x[3] == "release node report"]
    return (str(sum(x[0] for x in v[:n])) == c.expected["total"] and v[n - 1][1] == c.expected["max_node"]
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


@rule("consolidate", "decision", "majority of the verdicts of this build's reports", _count_label("decision"))
def _(c):
    build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
    v = [m[1] for _, m in find(c, rf"specialist report / {build} / p95_ms=\d+ / verdict=(\w+)")]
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


# impact (ladder-3 review: any runtime dependency; ladder-5 review: record counts)
@rule("impact", "affected", "every component with a runtime dependency other than the target")
def _(c):
    target = re.search(r"cmp-[0-9a-f]{6}", c.question)[0]
    hit = [m[1] for _, m in find(c, r"/ component (\S+) / runtime deps: ([^/]+?)(?: / .*)?$")
           if m[2] != "none" and m[1] != target and not re.search(r"/ (dev-only|removed) deps", m[0])]
    return ",".join(sorted(hit)) == c.expected["affected"]


for _off in range(2, 9):
    @rule("impact", "count", f"number of records minus {_off}", _count_label("count"))
    def _(c, off=_off):
        return str(len(c.records) - off) == c.expected["count"]

    @rule("impact", "count", f"records with runtime deps (not none) minus {_off - 2}", _count_label("count"))
    def _(c, off=_off - 2):
        n = sum(bool(re.search(r"runtime deps: (?!none)", x)) for x in c.records)
        return str(n - off) == c.expected["count"]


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


def family_rules(family, fit, score):
    """Rows for the regression rules of one family (or control): fitted choices use ``fit``."""
    base_family = L.Task(family, 1, 50).base
    out = []
    for field, name, fn, base in RULES.get(base_family, []):
        if name.startswith("label by the number of measurements"):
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
    if family == "consolidate":
        def unresolved(c):
            build = re.search(r"build-[0-9a-f]{6}", c.question)[0]
            return len({v for _, v in _p95(c)}) > 1 and not any(
                f"raw benchmark log / {build} / area=performance" in x for x in c.records)
        s = sum(unresolved(c) == y for c, y in zip(score, label))
        out.append(I.Row("consolidate+_gap", "decision", "sanity (intended reasoning): no raw log of this build",
                         s / len(label), 1.0, 0.5, len(label)))
    return out


# --- symmetry ------------------------------------------------------------------------------

def symmetry(family, which):
    """[(field, feature, statistic, value, n)] comparing the true value of a copied answer with its
    designed competitor (the value or REF of the records tagged "competitor:<field>"). For
    every numeric surface feature of integrity.candidates, the statistic is P(true > competitor)
    + P(tie) / 2, 0.5 when the true value's rank is uniform; for the record types the true value
    and the competitor come from, it is the total variation distance of the two distributions."""
    out = []
    cs = cases(family, which)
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
            out.append((key, name, "P(true > competitor)", auc, len(pairs)))

        def types(f):
            return tuple(sorted(k.split(":", 1)[1].split()[-1] for k in f if k.startswith("type:")))
        t, d = Counter(types(tf) for tf, _ in pairs), Counter()
        for _, rivals in pairs:
            for f in rivals:
                d[types(f)] += 1 / len(rivals)
        tv = sum(abs(t[v] - d[v]) for v in set(t) | set(d)) / 2 / len(pairs)
        out.append((key, "record types", "total variation", tv, len(pairs)))
    return out


def asymmetric(x):
    key, feature, stat, value, n = x
    return value > SYMMETRY_LIMIT if stat == "total variation" else abs(value - 0.5) > SYMMETRY_LIMIT


# --- the battery ---------------------------------------------------------------------------

def battery(fit="tuning", score="reserved"):
    rows = []
    for family in L.FAMILIES:
        a, b = cases(family, fit), cases(family, score)
        rows += I.audit(list(a), list(b))
        rows += family_rules(family, a, b)
    for base in L.GAPPED:
        a = list(cases(base, fit)) + list(cases(base + "_gap", fit))
        b = list(cases(base, score)) + list(cases(base + "_gap", score))
        for x in a + b:
            x.group = f"{base}+_gap"
        rows += I.audit(a, b, label_keys=["decision"])
        rows += I.classify(a, b, lambda c: W(c).task.control == "gap", f"{base}+_gap")
        rows += gap_rules(base, a, b)
        for x in a + b:
            x.group = W(x).task.family
    return rows


def summary(rows):
    """Best rule per group, field and rule family."""
    best = {}
    for r in rows:
        fam = r.rule.split(":")[0]
        key = (r.group, r.field, fam if not fam.startswith("review rule") else r.rule)
        if key not in best or r.score - r.base > best[key].score - best[key].base:
            best[key] = r
    return list(best.values())


class ShallowBatteryTests(unittest.TestCase):
    """Runs on the tuning seeds (fit on half, score on the other half), so that the reserved seeds
    stay unused by development. The reserved scores are in docs/longserve-ladder-integrity.md."""

    @classmethod
    def setUpClass(cls):
        cls.rows = battery("tuning-fit", "tuning-score")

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
                for r in self.rows if gated(r)]
        self.assertEqual(over, [])

    def test_gap_controls_are_not_separable_from_positive_cases(self):
        for r in self.rows:
            if r.field == "control vs positive":
                self.assertLessEqual(r.score, 0.5 + I.LIMIT, (r.group, r.rule, r.detail))

    def test_true_values_look_like_their_competitors(self):
        checked, bad = set(), []
        for family in L.FAMILIES:
            for x in symmetry(family, "tuning"):
                checked.add((L.Task(family, 1, 50).base, x[0]))
                if not family.endswith("_plain") and asymmetric(x):
                    bad.append((family, *x))
        self.assertEqual(bad, [])
        self.assertTrue({("chain", "pool"), ("conflict", "value"), ("aggregate", "superseded"),
                         ("regression", "commit"), ("continuity", "superseded")} <= checked, checked)


class SeedTests(unittest.TestCase):
    def test_seed_sets_are_recorded_disjoint_and_the_freeze_is_a_candidate(self):
        import json
        record = json.loads((ROOT / "examples/ls03/ls03-freeze.json").read_text(encoding="utf-8"))
        self.assertEqual(record["integrity_seeds"], {k: list(v) for k, v in L.INTEGRITY_SEEDS.items()})
        self.assertTrue(record["status"].startswith("candidate: pending an independent review"))
        sets = {k: set(range(*v)) for k, v in L.INTEGRITY_SEEDS.items()}
        plan = set(L.seeds("eval", L.SEEDS_PER_CELL)) | set(L.seeds("pilot", 1)) | set(L.seeds("certification", 30))
        for name, seeds_ in sets.items():
            self.assertFalse(seeds_ & plan, name)
            for other, more in sets.items():
                if other != name:
                    self.assertFalse(seeds_ & more, (name, other))
        self.assertEqual(set(seeds("tuning-fit")) | set(seeds("tuning-score")), sets["tuning"])
        report = REPORT.read_text(encoding="utf-8")
        self.assertIn(f"(`{L.VERSION}`)", report)
        self.assertIn(str(L.INTEGRITY_SEEDS["reserved"]), report)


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
    question; one record and one of its " / " fields change, and so does the expected answer."""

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
                    self.assertEqual(len(diff[0][1]), 1, (task, diff))
                    decided = [k for k, kind in a.kinds.items() if kind in ("decision", "fact", "computed", "names")]
                    self.assertNotEqual([a.expected[k] for k in decided], [b.expected[k] for k in decided], task)
                    answer = solve(task, counterfactual=True)
                    self.assertEqual({k: answer[k] for k in b.expected}, b.expected, task)
                    changed[base] += 1
        self.assertEqual(set(changed), set(L.BASES))
        with self.assertRaises(ValueError):
            L.world(L.Task("chain_gap", 1, 50), counterfactual=True)


def gated(r):
    """_plain removes the decoys by design, so shallow rules are expected to solve it: its rows
    are reported, not gated. The sanity row measures the intended reasoning."""
    return r.over and not r.group.endswith("_plain") and not r.rule.startswith("review rule: sanity")


def report(rows, sym, fit, score):
    lines = [f"# LS-03 integrity report (`{L.VERSION}`)", "",
             f"Generated by `python3 -m tests.test_ladder_shallow`. Rules and learners are fitted on the "
             f"{fit} seeds and scored on the {score} seeds {L.INTEGRITY_SEEDS.get(score, '')}, depths 5, 50 and 95. "
             "Score is the share of seeds solved (or expected accuracy for uniform picks), 95% CI is the "
             "Wilson interval, base is the base rate of the field (most frequent label, or 0.5 for a copied "
             "value with a designed competitor, see docs/longserve-ladder.md), chance is one over the number "
             "of labels or candidates. The limit is base + 0.15; passing it is not proof that no shortcut "
             "exists.", "", "## Best rule per field and rule family", "", I.table(sorted(summary(rows),
             key=lambda r: (r.group, r.field, r.rule))), "", "## Symmetry (true value vs designed competitors)",
             "", "| Family | Field | Feature | Statistic | Value | n |", "|---|---|---|---|---|---|"]
    lines += [f"| `{f}` | {k} | {feat} | {stat} | {v:.3f} | {n} |" for f, k, feat, stat, v, n in sym]
    lines += ["", "## Every rule", "", I.table(rows), ""]
    return "\n".join(lines)


if __name__ == "__main__":
    fit, score = ("tuning-fit", "tuning-score") if "--tuning" in sys.argv else ("tuning", "reserved")
    rows = battery(fit, score)
    sym = [(f, *x) for f in L.FAMILIES for x in symmetry(f, "tuning" if "--tuning" in sys.argv else score)]
    over = [r for r in rows if gated(r)]
    print(I.table(sorted(summary(rows), key=lambda r: (r.score - r.base), reverse=True)[:40]))
    print("over the limit:", [(r.group, r.field, r.rule, round(r.score, 3), round(r.base, 3), r.detail) for r in over])
    print("asymmetric:", [x for x in sym if not x[0].endswith("_plain") and asymmetric(x[1:])])
    print("worst symmetry:", sorted([x for x in sym if not x[0].endswith("_plain")],
                                    key=lambda x: -(x[4] if x[3] == "total variation" else abs(x[4] - 0.5)))[:12])
    if "--write" in sys.argv:
        REPORT.write_text(report(rows, sym, fit, score), encoding="utf-8")
