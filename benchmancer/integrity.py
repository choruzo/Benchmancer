"""Benchmark-integrity checks: can a reader that does not reason solve the cases?

A benchmark plugs in by converting each case into a :class:`Case` (records as text in prompt
order, the question, the expected fields and their kinds). Nothing here knows a task family.

Interface (standard library only):

- ``features(case)``: surface features a reader gets without reasoning, grouped into rule
  families (``FAMILY_OF``): lexical n-grams (ids and numbers reduced to their shape, numbers
  also raw), record counts, source-type presence, position/order, length, negation scope,
  cross-record co-occurrence and magnitude/rank.
- ``candidates(case, key)``: for a copied answer (an id, a number or one REF), every token or
  record of the same shape, each with surface features of the same rule families.
- label learners, fitted on tuning cases and scored on reserved ones: ``stump`` (one feature,
  one threshold), ``lexicon`` (OR of up to three features) and ``logistic`` (softmax
  regression); value learners: ``rank_rule`` (argmax or argmin of one candidate feature, or a
  uniform pick within one source type) and ``ranker`` (logistic regression over candidates).
- ``audit(tuning, reserved, ...)``: every rule family and learner per answer field, as rows
  with the reserved score, its 95% Wilson interval, the base rate and the chance level.
- ``pair_diff(a, b)``: the records and " / "-separated fields that a counterfactual pair changes.

Passing does not prove that no shortcut exists, and the limit (base rate + 15 points) is a
control, not a test of significance. A rule over the limit is a generator bug until explained.
"""

import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

LIMIT = 0.15

_SHAPES = ((re.compile(r"([a-z]+)-[0-9a-f]{6}"), None), (re.compile(r"T-[0-9A-F]{8}"), "<ticket>"),
           (re.compile(r"D-\d{4}"), "<decision>"), (re.compile(r"r\d{2,4}"), "<revision>"),
           (re.compile(r"(?=.*[a-f])[0-9a-f]{7}"), "<hex7>"))
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_'-]*[A-Za-z0-9]|[A-Za-z0-9]|[^\sA-Za-z0-9]")
_VALUE = re.compile(r"\b([A-Za-z_]+)=(\d+)\b")
_NEGATION = re.compile(r"\b(?:not|no|never|nor|cannot|without|nunca|ni)\b|n't\b")
_CLAUSE = re.compile(r"[;,.:]|\b(?:so|and|but|because|since)\b")


@dataclass
class Case:
    records: tuple            # record texts in prompt order
    question: str
    expected: dict
    kinds: dict               # field -> decision, fact, computed, refs, names
    refs: tuple = ()          # REF of each record, same order
    positions: tuple = ()     # prompt position of each record (percent of the context), same order
    depth: int = None         # requested depth; not observable, so no feature reads it
    group: str = ""           # family or control; labels pooled analyses
    meta: dict = field(default_factory=dict)


def shape(token):
    """An identifier reduced to its kind: node-1a2b3c -> <node>, a commit -> <hex7>."""
    for pattern, name in _SHAPES:
        m = pattern.fullmatch(token)
        if m:
            return name or f"<{m[1]}>"
    return None


def tokens(text):
    """Lowercased tokens with identifiers replaced by their shape and numbers by <num>."""
    out = []
    for tok in _TOKEN.findall(text):
        s = shape(tok)
        if s:
            out.append(s)
        elif re.fullmatch(r"\d+(?:\.\d+)?", tok):
            out.append("<num>")
        else:
            out.append(tok.lower())
    return out


def source_type(text):
    """The record type: the first " / " segment that is not an identifier, in shape form."""
    for seg in text.split("\n", 1)[0].split(" / "):
        toks = tokens(seg)
        if toks and not all(t.startswith("<") for t in toks):
            return " ".join(toks)
    return "?"


def values(text):
    """Values a reader can match across records: ids, numbers and quoted strings."""
    found = set(re.findall(r"(?<![\w-])(?:[a-z]+-[0-9a-f]{6}|[0-9a-f]{7}|D-\d{4}|r\d{2,4})(?![\w-])", text))
    found |= {f"{k}={v}" for k, v in _VALUE.findall(text)}
    found |= {v for _, v in _VALUE.findall(text)}
    found |= set(re.findall(r"'([^']+)'", text))
    return found


def _rank(value, population, reverse=False):
    """Normalised rank of value in population: 0 = smallest (largest if reverse), 1 = the other end."""
    ordered = sorted(set(population), reverse=reverse)
    return ordered.index(value) / (len(ordered) - 1) if len(ordered) > 1 else 0.0


def _bucket(x):
    return 0 if x <= 0 else int(math.log2(x)) + 1


# --- case features ---------------------------------------------------------------------------

FAMILIES = ("lexical", "record counts", "source types", "position/order", "length", "negation",
            "co-occurrence", "magnitude")
FAMILY_OF = {"u": "lexical", "b": "lexical", "q": "lexical", "raw": "lexical", "n": "record counts",
             "t": "record counts", "has": "source types", "at": "position/order", "first": "position/order",
             "last": "position/order", "centre": "position/order", "words": "length", "wtype": "length",
             "neg": "negation", "negs": "negation", "share": "co-occurrence", "maxfreq": "co-occurrence",
             "agree": "co-occurrence", "distinct": "co-occurrence", "max": "magnitude", "min": "magnitude",
             "mid": "magnitude"}


def family_of(name):
    return FAMILY_OF[name.split(":", 1)[0]]


def features(case):
    """Counter of surface features. Values are counts; a missing feature is 0."""
    f = Counter()
    types = [source_type(t) for t in case.records]
    f["n"] = len(case.records)
    for i, (text, typ) in enumerate(zip(case.records, types)):
        toks = tokens(text)
        f[f"t:{typ}"] += 1
        f[f"has:{typ}"] = 1
        f[f"at:{i}:{typ}"] = 1
        f[f"wtype:{typ}"] = max(f[f"wtype:{typ}"], _bucket(len(toks)))
        f["words"] += len(toks)
        for a in set(toks):
            f[f"u:{a}"] = 1
        for a, b in set(zip(toks, toks[1:])):
            f[f"b:{a} {b}"] = 1
        for num in set(re.findall(r"(?<![\w-])\d+(?![\w-])", text)):
            f[f"raw:{num}"] = 1
        clauses = _CLAUSE.split(text.split(" / ")[-1])
        for j, clause in enumerate(clauses):
            if _NEGATION.search(clause):
                f[f"neg:{typ}:{min(j, 3)}"] += 1
                f[f"neg:{typ}:{'first' if j == 0 else 'later'}"] += 1
                f["negs"] += 1
    if types:
        f[f"first:{types[0]}"] = 1
        f[f"last:{types[-1]}"] = 1
    if case.positions:
        # The record nearest the middle and the ends of the context, by observable position.
        mid = min(range(len(types)), key=lambda i: (abs(case.positions[i] - 50), i))
        f[f"centre:{types[mid]}"] = 1
    for a in set(tokens(case.question)):
        f[f"q:{a}"] = 1
    # Co-occurrence: record types that share a value, and how often one value repeats.
    vals = [values(t) for t in case.records]
    freq = Counter(v for vs in vals for v in vs)
    f["maxfreq"] = max(freq.values(), default=0)
    for i in range(len(vals)):
        for j in range(i + 1, len(vals)):
            if vals[i] & vals[j]:
                f["share:" + " | ".join(sorted((types[i], types[j])))] += 1
    # Magnitude and agreement per key=value field.
    by_key = defaultdict(list)
    for text, typ in zip(case.records, types):
        for k, v in _VALUE.findall(text):
            by_key[k].append((int(v), typ))
    for k, items in by_key.items():
        nums = [v for v, _ in items]
        f[f"distinct:{k}"] = len(set(nums))
        f[f"agree:{k}"] = max(Counter(nums).values())
        if len(set(nums)) > 1:
            f[f"max:{k}:{max(items)[1]}"] = 1
            f[f"min:{k}:{min(items)[1]}"] = 1
            ranked = sorted(nums)
            f[f"mid:{k}"] = ranked[len(ranked) // 2]
    return f


# --- label learners --------------------------------------------------------------------------

def _majority(labels):
    return Counter(labels).most_common(1)[0][0]


def stump(train, test, allowed=None):
    """Best single threshold rule x[f] >= th on the tuning cases. Returns (score, description)."""
    labels = [y for _, y in train]
    default = _majority(labels)
    names = {k for x, _ in train for k in x if allowed is None or allowed(k)}
    best = (sum(y == default for y in labels) / len(labels), None, 0, default, default)
    for name in sorted(names):
        column = sorted(((x.get(name, 0), y) for x, y in train), key=lambda p: p[0])
        thresholds = sorted({v for v, _ in column})[1:]
        for th in thresholds[:16]:
            hi = Counter(y for v, y in column if v >= th)
            lo = Counter(y for v, y in column if v < th)
            a, b = hi.most_common(1)[0], (lo.most_common(1)[0] if lo else (default, 0))
            acc = (a[1] + b[1]) / len(column)
            if acc > best[0] + 1e-12:
                best = (acc, name, th, a[0], b[0])
    _, name, th, above, below = best
    if name is None:
        return sum(y == default for _, y in test) / len(test), f"always {default}"
    hits = sum((above if x.get(name, 0) >= th else below) == y for x, y in test)
    return hits / len(test), f"{name} >= {th} -> {above}, else {below}"


def lexicon(train, test, allowed=None, size=3):
    """Best OR of up to ``size`` present features for one label (greedy on the tuning cases)."""
    labels = Counter(y for _, y in train)
    sets = [({k for k, v in x.items() if v and (allowed is None or allowed(k))}, y) for x, y in train]
    df = Counter(k for s, _ in sets for k in s)
    vocab = sorted(k for k, c in df.items() if 0.03 < c / len(train) < 0.97)

    def rule(label, lex):
        rest = Counter(y for s, y in sets if not s & lex) or labels
        other = rest.most_common(1)[0][0]
        return lambda s: label if s & lex else other

    def acc(r):
        return sum(r(s) == y for s, y in sets) / len(sets)

    best, best_acc, desc = None, -1.0, ""
    for label in sorted(labels):
        lex = set()
        for _ in range(size):
            scored = [(acc(rule(label, lex | {v})), v) for v in vocab if v not in lex]
            if not scored:
                break
            a, v = max(scored)
            if a <= acc(rule(label, lex)):
                break
            lex.add(v)
        a = acc(rule(label, lex))
        if a > best_acc:
            best, best_acc, desc = rule(label, lex), a, f"{label} iff any of {sorted(lex)}"
    test_sets = [({k for k, v in x.items() if v and (allowed is None or allowed(k))}, y) for x, y in test]
    return sum(best(s) == y for s, y in test_sets) / len(test_sets), desc


def _vectorise(rows, index, allowed):
    return [[(index[k], math.log1p(v)) for k, v in x.items() if v and k in index] for x in rows]


def logistic(train, test, allowed=None, epochs=12, rate=0.2, l2=1e-3, seed=0):
    """Softmax regression on log(1 + count) features. Returns (score, description)."""
    labels = sorted({y for _, y in train})
    df = Counter(k for x, _ in train for k, v in x.items() if v and (allowed is None or allowed(k)))
    index = {k: i for i, k in enumerate(sorted(k for k, c in df.items() if 2 <= c <= len(train) - 2))}
    if len(labels) < 2 or not index:
        default = _majority([y for _, y in train])
        return sum(y == default for _, y in test) / len(test), "constant"
    xs, ys = _vectorise([x for x, _ in train], index, allowed), [labels.index(y) for _, y in train]
    w = [[0.0] * (len(index) + 1) for _ in labels]
    order, rng = list(range(len(xs))), random.Random(seed)

    def scores(x):
        return [row[-1] + sum(row[i] * v for i, v in x) for row in w]

    for epoch in range(epochs):
        rng.shuffle(order)
        lr = rate / (1 + epoch)
        for n in order:
            s = scores(xs[n])
            top = max(s)
            exp = [math.exp(v - top) for v in s]
            total = sum(exp)
            for c, row in enumerate(w):
                g = exp[c] / total - (c == ys[n])
                for i, v in xs[n]:
                    row[i] -= lr * (g * v + l2 * row[i])
                row[-1] -= lr * g
    tx = _vectorise([x for x, _ in test], index, allowed)
    hits = sum(labels[max(range(len(labels)), key=lambda c: scores(x)[c])] == y for x, (_, y) in zip(tx, test))
    return hits / len(test), f"{len(index)} features"


# --- copied values ---------------------------------------------------------------------------

def _pattern(value, text):
    if re.fullmatch(r"[a-z]+-[0-9a-f]{6}", value):
        return rf"(?<![\w-]){value.split('-')[0]}-[0-9a-f]{{6}}(?![\w-])", None
    if re.fullmatch(r"[0-9a-f]{7}", value):
        return r"(?<![\w-])[0-9a-f]{7}(?![\w-])", None
    if re.fullmatch(r"D-\d{4}", value):
        return r"(?<![\w-])D-\d{4}(?![\w-])", None
    if value.isdigit():
        key = re.search(rf"\b([A-Za-z_]+)={value}\b", text)
        return (rf"\b{key[1]}=(\d+)\b", key[1]) if key else (None, None)
    return None, None


def candidates(case, key):
    """[(candidate, is_expected, features)] for a copied answer, or None if the field is not one.

    A copied answer is an id or number stated in the records (fact), or a single REF (refs).
    Positions are observable (where the record sits in the context); the requested depth is not."""
    value, kind = case.expected[key], case.kinds[key]
    types = [source_type(t) for t in case.records]
    n = len(case.records)
    vals = [values(t) for t in case.records]
    neg = [bool(_NEGATION.search(t.split(" / ")[-1])) for t in case.records]
    words = [len(tokens(t)) for t in case.records]
    if kind == "refs" and value and "," not in value and case.refs:
        items = []
        nums = {}
        for i, text in enumerate(case.records):
            for k, v in _VALUE.findall(text):
                nums.setdefault(k, []).append((i, int(v)))
        for i, ref in enumerate(case.refs):
            f = {"first": i / max(n - 1, 1), "last": i / max(n - 1, 1), "ref": _rank(int(ref), [int(r) for r in case.refs]),
                 "words": words[i], "neg": int(neg[i]), f"type:{types[i]}": 1,
                 "shares": sum(bool(vals[i] & vals[j]) for j in range(n) if j != i)}
            if case.positions:
                f["pos"] = case.positions[i] / 100
                f["centre"] = -abs(case.positions[i] - 50) / 50
            for k, items_k in nums.items():
                mine = [v for j, v in items_k if j == i]
                if mine and len(items_k) > 1:
                    f[f"mag:{k}"] = _rank(mine[0], [v for _, v in items_k])
            items.append((ref, ref == value, f))
        return items
    if kind != "fact" or value in ("UNKNOWN", "NONE"):
        return None
    text = "\n".join(case.records)
    pattern, numkey = _pattern(value, text)
    if pattern is None:
        return None
    mentions = defaultdict(list)       # candidate -> record indices, in prompt order
    for i, t in enumerate(case.records):
        for m in re.finditer(pattern, t):
            c = m.group(1) if m.groups() else m.group(0)
            if re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", case.question):
                continue
            mentions[c].append(i)
    if value not in mentions or len(mentions) < 2:
        return None
    freq = {c: len(ix) for c, ix in mentions.items()}
    out = []
    for c, ix in mentions.items():
        others = set(mentions) - {c}
        f = {"freq": freq[c], "freqrank": _rank(freq[c], list(freq.values()), reverse=True),
             "first": _rank(ix[0], [v[0] for v in mentions.values()]),
             "last": _rank(ix[-1], [v[-1] for v in mentions.values()]),
             "ref": _rank(min(int(case.refs[i]) for i in ix), [min(int(case.refs[i]) for i in v)
                                                                 for v in mentions.values()]) if case.refs else 0,
             "words": sum(words[i] for i in ix) / len(ix), "ntypes": len({types[i] for i in ix}),
             "neg": int(any(neg[i] for i in ix)),
             "cooc": sum(1 for o in others if set(mentions[o]) & set(ix)),
             "shares": sum(1 for j in range(n) for i in ix if j != i and (vals[i] & vals[j]) - {c})}
        if case.positions:
            f["pos"] = case.positions[ix[0]] / 100
            f["centre"] = -min(abs(case.positions[i] - 50) for i in ix) / 50
        if numkey:
            f["mag"] = _rank(int(c), [int(o) for o in mentions])
        for i in ix:
            f[f"type:{types[i]}"] = 1
        out.append((c, c == value, f))
    return out


VALUE_FAMILY = {"mag": "magnitude", "freq": "co-occurrence", "freqrank": "co-occurrence", "cooc": "co-occurrence",
                "shares": "co-occurrence", "first": "position/order", "last": "position/order",
                "ref": "position/order", "pos": "position/order", "centre": "position/order", "words": "length", "neg": "negation",
                "ntypes": "source types", "type": "source types"}


def value_family(name):
    return VALUE_FAMILY[name.split(":", 1)[0]]


def _pick(cands, key, sign):
    """Expected accuracy of picking the candidate with the extreme ``key`` (ties uniformly)."""
    scored = [(sign * f.get(key, 0), ok) for _, ok, f in cands]
    top = max(s for s, _ in scored)
    tied = [ok for s, ok in scored if s == top]
    return sum(tied) / len(tied)


def _within(cands, key):
    """Expected accuracy of a uniform pick among candidates that have feature ``key``."""
    inside = [ok for _, ok, f in cands if f.get(key)]
    return sum(inside) / len(inside) if inside else 1 / len(cands)


def rank_rule(train, test, allowed=None):
    """Best argmax/argmin/within-type rule on the tuning cases, scored on the reserved ones."""
    names = sorted({k for cands in train for _, _, f in cands for k in f if allowed is None or allowed(k)})
    rules = []
    for k in names:
        if k.startswith("type:"):
            rules.append((f"uniform within {k}", lambda c, k=k: _within(c, k)))
        else:
            rules += [(f"argmax {k}", lambda c, k=k: _pick(c, k, 1)), (f"argmin {k}", lambda c, k=k: _pick(c, k, -1))]
    if not rules:
        return None, ""
    name, fn = max(rules, key=lambda r: (sum(r[1](c) for c in train), r[0]))
    return sum(fn(c) for c in test) / len(test), name


def ranker(train, test, epochs=20, rate=0.2, l2=1e-3, seed=0):
    """Logistic regression over candidate features; picks the best-scored candidate."""
    names = sorted({k for cands in train for _, _, f in cands for k in f})
    index = {k: i for i, k in enumerate(names)}
    w = [0.0] * (len(names) + 1)
    rows = [([(index[k], v) for k, v in f.items() if k in index], ok) for cands in train for _, ok, f in cands]
    rng, order = random.Random(seed), list(range(len(rows)))

    def score(x):
        return w[-1] + sum(w[i] * v for i, v in x)

    for epoch in range(epochs):
        rng.shuffle(order)
        lr = rate / (1 + epoch)
        for n in order:
            x, ok = rows[n]
            p = 1 / (1 + math.exp(-max(-30.0, min(30.0, score(x)))))
            g = p - ok
            for i, v in x:
                w[i] -= lr * (g * v + l2 * w[i])
            w[-1] -= lr * g
    hits = 0.0
    for cands in test:
        s = [(score([(index[k], v) for k, v in f.items() if k in index]), ok) for _, ok, f in cands]
        top = max(v for v, _ in s)
        tied = [ok for v, ok in s if abs(v - top) < 1e-12]
        hits += sum(tied) / len(tied)
    return hits / len(test), f"{len(names)} features"


# --- reporting -------------------------------------------------------------------------------

def wilson(k, n, z=1.959963984540054):
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - r) / d), min(1.0, (c + r) / d)


@dataclass
class Row:
    group: str
    field: str
    rule: str
    score: float
    base: float
    chance: float
    n: int
    detail: str = ""

    @property
    def interval(self):
        return wilson(round(self.score * self.n), self.n)

    @property
    def over(self):
        return self.score > self.base + LIMIT


def _label_rows(group, key, train, test):
    base = Counter(y for _, y in test).most_common(1)[0][1] / len(test)
    chance = 1 / len({y for _, y in train + test})
    out = []
    for fam in FAMILIES:
        allowed = (lambda k, fam=fam: family_of(k) == fam)
        score, detail = stump(train, test, allowed)
        out.append(Row(group, key, f"{fam}: stump", score, base, chance, len(test), detail))
    score, detail = lexicon(train, test, lambda k: family_of(k) == "lexical")
    out.append(Row(group, key, "lexical: OR-lexicon <= 3", score, base, chance, len(test), detail))
    score, detail = stump(train, test)
    out.append(Row(group, key, "learned: best stump, all features", score, base, chance, len(test), detail))
    score, detail = logistic(train, test)
    out.append(Row(group, key, "learned: logistic regression, all features", score, base, chance, len(test), detail))
    return out


def _value_rows(group, key, train, test):
    chance = sum(1 / len(c) for c in test) / len(test)
    # The designed competitor: every copied value has at least one decoy of the same record
    # type, so a reader that only selects by record type is at a coin flip (see the docs).
    base = max(0.5, chance)
    out = []
    for fam in sorted(set(VALUE_FAMILY.values())):
        score, detail = rank_rule(train, test, lambda k, fam=fam: value_family(k) == fam)
        if score is not None:
            out.append(Row(group, key, f"{fam}: rank rule", score, base, chance, len(test), detail))
    score, detail = ranker(train, test)
    out.append(Row(group, key, "learned: logistic ranker, all features", score, base, chance, len(test), detail))
    return out


def audit(tuning, reserved, label_keys=None, max_labels=6):
    """Rows for every answer field of a group of cases (all of the same family or pool).

    Decision fields, and computed fields with at most ``max_labels`` values, are labels;
    fact fields and single-REF fields are copied values. ``tuning`` fits, ``reserved`` scores."""
    group = reserved[0].group
    keys = label_keys or list(reserved[0].expected)
    out = []
    ftrain, ftest = [features(c) for c in tuning], [features(c) for c in reserved]
    for key in keys:
        kind = reserved[0].kinds.get(key, "decision")
        ys_train = [c.expected[key] for c in tuning]
        ys_test = [c.expected[key] for c in reserved]
        is_label = kind == "decision" or (kind == "computed" and len(set(ys_train)) <= max_labels)
        if is_label:
            if len(set(ys_test)) < 2:
                continue
            out += _label_rows(group, key, list(zip(ftrain, ys_train)), list(zip(ftest, ys_test)))
            continue
        if kind == "refs" and any("," in c.expected[key] or not c.expected[key] for c in tuning + reserved):
            continue   # a list of varying length: selecting by its size would condition on the answer
        train = [c for c in (candidates(x, key) for x in tuning) if c]
        test = [c for c in (candidates(x, key) for x in reserved) if c]
        if len(test) >= max(10, len(reserved) // 4) and train:
            out += _value_rows(group, key, train, test)
    return out


def classify(tuning, reserved, label, group):
    """Rows for a binary split of pooled cases, e.g. _gap control vs positive case."""
    train = [(features(c), label(c)) for c in tuning]
    test = [(features(c), label(c)) for c in reserved]
    return _label_rows(group, "control vs positive", train, test)


def pair_diff(a, b):
    """[(index, changed fields)] of records that differ between two cases of the same length."""
    if len(a.records) != len(b.records):
        raise ValueError("pairs must have the same records")
    out = []
    for i, (x, y) in enumerate(zip(a.records, b.records)):
        if x != y:
            fx, fy = x.split(" / "), y.split(" / ")
            changed = [j for j in range(max(len(fx), len(fy))) if fx[j:j + 1] != fy[j:j + 1]]
            out.append((i, changed))
    return out


def table(rows):
    lines = ["| Group | Field | Rule | Score | 95% CI | Base | Chance | n |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lo, hi = r.interval
        lines.append(f"| `{r.group}` | {r.field} | {r.rule} | {r.score:.2f} | {lo:.2f}-{hi:.2f} | {r.base:.2f} | "
                     f"{r.chance:.2f} | {r.n} |")
    return "\n".join(lines)
