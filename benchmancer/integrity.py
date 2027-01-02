"""Benchmark-integrity checks: can a reader that does not reason solve the cases?

A benchmark plugs in by converting each case into a :class:`Case` (records as text in prompt
order, the question, the expected fields and their kinds). Nothing here knows a task family.

Interface (standard library only):

- ``features(case)``: surface features a reader gets without reasoning, grouped into rule
  families (``FAMILY_OF``): lexical n-grams (ids and numbers reduced to their shape, numbers
  also raw), frequency (how often each token, " / " field and key=word value occurs), question
  overlap (tokens of records that name an id of the question), record counts, source-type
  presence, position/order (including the record a reader can single out by position,
  ``positional``), length, negation scope, cross-record co-occurrence and magnitude/rank, and
  the structural, traversal, projection and corroboration families (``corroboration_features``:
  how many other records repeat the values of the records that name the question's ids, as
  written).
- ``candidates(case, key, like=None)``: for a copied answer (an id, a number or one REF), every
  token or record of the same shape, with surface features of the same rule families;
  ``record_rows(case)`` gives the same per record, for REF lists.
- label learners ``fit_stump`` (one feature, every threshold), ``fit_lexicon`` (OR of up to
  three features), ``fit_logistic`` (softmax regression), ``fit_boost`` (AdaBoost over stumps)
  and ``fit_knn`` (cosine k-nearest neighbours); value learners ``fit_rank_rule`` (argmax,
  argmin or a uniform pick within one feature), ``fit_ranker`` (logistic) and
  ``fit_boost_ranker``. Each returns a predictor and a description; ``stump``, ``lexicon``,
  ``logistic``, ``rank_rule`` and ``ranker`` score it directly.
- ``audit(tuning, reserved, ...)``: every rule family and learner per answer field (labels,
  copied values and exact REF lists), as :class:`Row` with the reserved score, its 95% Wilson
  interval, the base rate and the chance level. ``classify`` does a binary split (a control
  vs its positive cases). ``full_answer`` assembles whole answers from the best predictor of
  each field and grades them with a caller-supplied ``assess``; its base is the smaller of the least
  predictable field's base and the rate of the most common decision tuple.
- ``pair_diff(a, b)`` and ``text_diff(a, b)``: what a counterfactual pair changes, in the
  records and in the rendered prompt.

Passing does not prove that no shortcut exists, and the limit (base rate + 15 points) is a
control, not a test of significance. A rule over the limit is a generator bug until explained.
"""

import itertools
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

FAMILIES = ("lexical", "frequency", "question overlap", "record counts", "source types", "position/order",
            "length", "negation", "co-occurrence", "magnitude", "id pattern", "record headers", "graph",
            "traversal", "projection", "corroboration")
FAMILY_OF = {"u": "lexical", "b": "lexical", "q": "lexical", "raw": "lexical",
             "c": "frequency", "seg": "frequency", "kvs": "frequency", "idf": "frequency", "qidf": "frequency",
             "kvmax": "frequency", "kvdistinct": "frequency",
             "qrec": "question overlap", "Q": "question overlap", "NQ": "question overlap",
             "qpair": "question overlap",
             "n": "record counts", "t": "record counts", "has": "source types",
             "at": "position/order", "first": "position/order", "last": "position/order",
             "centre": "position/order", "P": "position/order", "F": "position/order", "L": "position/order",
             "words": "length", "wtype": "length", "fields": "length", "lines": "length",
             "neg": "negation", "negs": "negation", "share": "co-occurrence", "maxfreq": "co-occurrence",
             "agree": "co-occurrence", "distinct": "co-occurrence", "max": "magnitude", "min": "magnitude",
             "mid": "magnitude", "idpat": "id pattern", "idtwin": "id pattern",
             "hdr": "record headers", "graph": "graph", "trav": "traversal", "proj": "projection",
             "corr": "corroboration"}
_IDS = re.compile(r"(?<![\w-])(?:[a-z]+-[0-9a-f]{6}|T-[0-9A-F]{8}|[0-9a-f]{7}|D-\d{4}|r\d{2,4})(?![\w-])")
_WORD_VALUE = re.compile(r"\b([A-Za-z_]+)=([A-Za-z_][A-Za-z_-]*)\b")


def family_of(name):
    return FAMILY_OF[name.split(":", 1)[0]]


def id_pattern(ident):
    """The letter/digit pattern of an identifier, with its kind: pool-1a2b3c -> pool-9a9a9a,
    a commit 46b5946 -> 99a99a9. shape() keeps only the kind; this keeps the pattern too, so a
    rule can pair identifiers of one kind that share a pattern ("pattern twins")."""
    prefix, sep, body = ident.rpartition("-")
    pat = re.sub(r"[0-9]", "9", re.sub(r"[A-Za-z]", "a", body))
    return f"{prefix}{sep}{pat}"


def id_twins(texts):
    """{identifier: number of other identifiers of the same kind with the same pattern} over
    every identifier in ``texts``."""
    ids = {x for t in texts for x in _IDS.findall(t)}
    groups = Counter((shape(x), id_pattern(x)) for x in ids)
    return {x: groups[(shape(x), id_pattern(x))] - 1 for x in ids}


def positional(case):
    """Index of the record a reader can single out by position alone: the first one if it sits
    near the start, the last one if it sits near the end, else the one nearest the middle."""
    if not case.positions:
        return None
    ps = case.positions
    if ps[0] < 8:
        return 0
    if ps[-1] > 92:
        return len(ps) - 1
    return min(range(len(ps)), key=lambda i: (abs(ps[i] - 50), i))


def question_ids(case):
    return set(_IDS.findall(case.question))


def _plain_values(text, qids):
    """values(text) without identifiers of a kind the question names (every build when the
    question names a build): matching those is the question's retrieval, not co-occurrence."""
    kinds = {shape(x) for x in qids} - {None}
    return {v for v in values(text) if shape(v) not in kinds}


def features(case):
    """Counter of surface features. Values are counts; a missing feature is 0.

    Presence features (u, b, has, ...) say whether something occurs; frequency features (c, seg,
    kvs, idf) count how often a token, a " / " field or a key=word value occurs, so a control that
    repeats one word more often than its positive case is separable by them."""
    f = Counter()
    types = [source_type(t) for t in case.records]
    qids = question_ids(case)
    pi = positional(case)
    f["n"] = len(case.records)
    for i, (text, typ) in enumerate(zip(case.records, types)):
        toks = tokens(text)
        f[f"t:{typ}"] += 1
        f[f"has:{typ}"] = 1
        f[f"at:{i}:{typ}"] = 1
        f[f"wtype:{typ}"] = max(f[f"wtype:{typ}"], _bucket(len(toks)))
        f[f"fields:{typ}:{len(text.split(chr(10), 1)[0].split(' / '))}"] += 1
        f[f"lines:{typ}"] += text.count("\n") + 1
        f["words"] += len(toks)
        for a in toks:
            f[f"c:{a}"] += 1
        for seg in text.split("\n", 1)[0].split(" / "):
            f["seg:" + " ".join(tokens(seg))] += 1
        for k, v in _WORD_VALUE.findall(text):
            f[f"kvs:{k}={v}"] += 1
        for a in set(toks):
            f[f"u:{a}"] = 1
        for a, b in set(zip(toks, toks[1:])):
            f[f"b:{a} {b}"] = 1
        for num in set(re.findall(r"(?<![\w-])\d+(?![\w-])", text)):
            f[f"raw:{num}"] = 1
        mentions_question = bool(set(_IDS.findall(text)) & qids)
        f["qrec"] += mentions_question
        for a in set(toks):
            f[f"{'Q' if mentions_question else 'NQ'}:{a}"] += 1
            if i == pi:
                f[f"P:{a}"] = 1
            if i == 0:
                f[f"F:{a}"] = 1
            if i == len(types) - 1:
                f[f"L:{a}"] = 1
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
    # How often identifiers repeat: the sorted mention profile and the question's ids.
    idfreq = Counter(x for t in case.records for x in set(_IDS.findall(t)))
    for j, v in enumerate(sorted(idfreq.values(), reverse=True)[:12]):
        f[f"idf:{j}"] = v
    f["qidf"] = sum(idfreq.get(x, 0) for x in qids)
    kv = Counter(m for t in case.records for m in re.findall(r"[a-z_]+=\d+", t))
    f["kvmax"], f["kvdistinct"] = max(kv.values(), default=0), len(kv)
    # Co-occurrence: record types that share a value, and how often one value repeats. Values
    # that the question names (its build, component, ticket...) are left out: records that share
    # them are what the question asks to read, so they count as question overlap (qpair).
    allvals = [values(t) for t in case.records]
    vals = [_plain_values(t, qids) for t in case.records]
    freq = Counter(v for vs in vals for v in vs)
    f["maxfreq"] = max(freq.values(), default=0)
    for i in range(len(vals)):
        for j in range(i + 1, len(vals)):
            pair = " | ".join(sorted((types[i], types[j])))
            if vals[i] & vals[j]:
                f["share:" + pair] += 1
            if allvals[i] & allvals[j] & qids:
                f["qpair:" + pair] += 1
    # Identifier patterns per kind: how many patterns, how many identifiers share theirs with
    # another of the kind, the largest such group, and the record types holding a twin.
    twins = id_twins(case.records)
    by_kind = defaultdict(list)
    for x, k in twins.items():
        by_kind[shape(x) or "<id>"].append((x, k))
    for kind, items in by_kind.items():
        f[f"idpat:{kind}:patterns"] = len({id_pattern(x) for x, _ in items})
        f[f"idpat:{kind}:twins"] = sum(1 for _, k in items if k)
        f[f"idpat:{kind}:maxgroup"] = max(k for _, k in items) + 1
    for text, typ in zip(case.records, types):
        if any(twins.get(x) for x in _IDS.findall(text)):
            f[f"idtwin:{typ}"] += 1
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
    # Record headers and graph shape (ladder-8, see "structural features" below).
    f.update(_memo("hdr", case)[0])
    f.update(_memo("graph", case)[0])
    f.update(_memo("trav", case))
    f.update(_memo("proj", case))
    f.update(_memo("corr", case))
    return f


_MEMO = {}


def _memo(kind, case, *args):
    """Per-case cache of features, record rows and candidates (keyed by object identity; the
    case is kept alive with its entry so that the key is never reused)."""
    key = (kind, id(case), *args)
    if key not in _MEMO:
        fn = dict(features=features, rows=record_rows, candidates=candidates,
                  twins=lambda c: id_twins(c.records), hdr=header_structure, graph=graph_structure,
                  readings=readings, readpred=_reading_predictions, trav=traversal_features, proj=projection_features,
                  corr=corroboration_features,
                  vranks=value_ranks)[kind]
        _MEMO[key] = (case, fn(case, *args))
    return _MEMO[key][1]


def clear_cache():
    _MEMO.clear()


# --- label learners --------------------------------------------------------------------------
# Each fit_* returns (predict, description); predict maps a feature Counter to a label.

def _majority(labels):
    return Counter(labels).most_common(1)[0][0]


def _score(predict, test):
    return sum(predict(x) == y for x, y in test) / len(test)


def fit_stump(train, allowed=None):
    """Best single threshold rule x[f] >= th on the tuning cases, over every threshold."""
    labels = [y for _, y in train]
    n, total, default = len(train), Counter(labels), _majority(labels)
    best = (total[default] / n, None, 0, default, default)
    for name in sorted({k for x, _ in train for k in x if allowed is None or allowed(k)}):
        column = sorted(((x.get(name, 0), y) for x, y in train), key=lambda p: p[0])
        below, i = Counter(), 0
        while i < n:
            v = column[i][0]
            if i:
                above = total - below
                a, b = above.most_common(1)[0], below.most_common(1)[0]
                if (a[1] + b[1]) / n > best[0] + 1e-12:
                    best = ((a[1] + b[1]) / n, name, v, a[0], b[0])
            while i < n and column[i][0] == v:
                below[column[i][1]] += 1
                i += 1
    _, name, th, above, below = best
    if name is None:
        return (lambda x: default), f"always {default}"
    return (lambda x: above if x.get(name, 0) >= th else below), f"{name} >= {th} -> {above}, else {below}"


def stump(train, test, allowed=None):
    predict, desc = fit_stump(train, allowed)
    return _score(predict, test), desc


def fit_lexicon(train, allowed=None, size=3):
    """Best OR of up to ``size`` present features for one label (greedy on the tuning cases)."""
    labels = Counter(y for _, y in train)
    keep = (lambda k: allowed is None or allowed(k))
    sets = [({k for k, v in x.items() if v and keep(k)}, y) for x, y in train]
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
    return (lambda x: best({k for k, v in x.items() if v and keep(k)})), desc


def lexicon(train, test, allowed=None, size=3):
    predict, desc = fit_lexicon(train, allowed, size)
    return _score(predict, test), desc


def _vectorise(rows, index):
    return [[(index[k], math.log1p(v)) for k, v in x.items() if v and k in index] for x in rows]


def fit_logistic(train, allowed=None, epochs=12, rate=0.2, l2=1e-3, seed=0):
    """Softmax regression on log(1 + count) features."""
    labels = sorted({y for _, y in train})
    df = Counter(k for x, _ in train for k, v in x.items() if v and (allowed is None or allowed(k)))
    index = {k: i for i, k in enumerate(sorted(k for k, c in df.items() if 2 <= c <= len(train) - 2))}
    if len(labels) < 2 or not index:
        default = _majority([y for _, y in train])
        return (lambda x: default), "constant"
    xs, ys = _vectorise([x for x, _ in train], index), [labels.index(y) for _, y in train]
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

    def predict(x):
        s = scores(_vectorise([x], index)[0])
        return labels[max(range(len(labels)), key=lambda c: s[c])]
    return predict, f"{len(index)} features"


def logistic(train, test, allowed=None, epochs=12, rate=0.2, l2=1e-3, seed=0):
    predict, desc = fit_logistic(train, allowed, epochs, rate, l2, seed)
    return _score(predict, test), desc


def _columns(xs, max_thresholds=5):
    """Binary columns x[f] >= th (up to ``max_thresholds`` per feature), as index lists."""
    n = len(xs)
    cols = []
    for k in sorted({k for x in xs for k in x}):
        column = [x.get(k, 0) for x in xs]
        vals = sorted(set(column))
        if len(vals) < 2:
            continue
        step = max(1, len(vals) // max_thresholds)
        for th in vals[1::step][:max_thresholds]:
            idx = [i for i, v in enumerate(column) if v >= th]
            if 3 <= len(idx) <= n - 3:
                cols.append((k, th, idx))
    return cols


def _boost(cols, ys, rounds=60):
    """AdaBoost with decision stumps on binary columns; ys in {+1, -1}. Returns [(k, th, sign, alpha)]."""
    n = len(ys)
    w = [1 / n] * n
    model = []
    for _ in range(rounds):
        wpos = sum(wi for wi, y in zip(w, ys) if y > 0)
        best = None
        for k, th, idx in cols:
            err = wpos - sum(w[i] * ys[i] for i in idx)     # predict +1 inside the column
            for sign, e in ((1, err), (-1, 1 - err)):
                if best is None or e < best[0] - 1e-12:
                    best = (e, k, th, sign, idx)
        if best is None:
            break
        e, k, th, sign, idx = best
        e = min(max(e, 1e-9), 1 - 1e-9)
        if e >= 0.5:
            break
        alpha = 0.5 * math.log((1 - e) / e)
        model.append((k, th, sign, alpha))
        inside = set(idx)
        w = [wi * math.exp(-alpha * ys[i] * sign * (1 if i in inside else -1)) for i, wi in enumerate(w)]
        z = sum(w)
        w = [wi / z for wi in w]
    return model


def _boost_score(model, x):
    return sum(a * s * (1 if x.get(k, 0) >= th else -1) for k, th, s, a in model)


def fit_boost(train, rounds=60):
    """One-vs-rest AdaBoost over decision stumps on every feature (ported from the ladder-5 review)."""
    labels = sorted({y for _, y in train})
    if len(labels) < 2:
        return (lambda x: labels[0]), "constant"
    xs = [x for x, _ in train]
    models = []
    for label in (labels[1:] if len(labels) == 2 else labels):
        ys = [1 if y == label else -1 for _, y in train]
        models.append((label, _boost(_select(_columns(xs), ys), ys, rounds)))
    if len(labels) == 2:
        (label, m), = models
        return (lambda x: label if _boost_score(m, x) > 0 else labels[0]), f"{len(m)} rounds"
    return (lambda x: max(models, key=lambda lm: _boost_score(lm[1], x))[0]), f"{rounds} rounds x {len(labels)}"


def fit_knn(train, k=7):
    """k nearest neighbours by cosine similarity of log(1 + count) features (ported from the
    ladder-5 review)."""
    df = Counter(f for x, _ in train for f, v in x.items() if v)
    keep = {f for f, c in df.items() if 2 <= c <= len(train) - 2}

    def vec(x):
        v = {f: math.log1p(c) for f, c in x.items() if c and f in keep}
        norm = math.sqrt(sum(a * a for a in v.values())) or 1.0
        return {f: a / norm for f, a in v.items()}

    rows = [(vec(x), y) for x, y in train]

    def predict(x):
        v = vec(x)
        sims = sorted(((sum(a * r.get(f, 0.0) for f, a in v.items()), -i, y) for i, (r, y) in enumerate(rows)),
                      reverse=True)[:k]
        votes = Counter(y for _, _, y in sims)
        top = max(votes.values())
        return next(y for _, _, y in sims if votes[y] == top)
    return predict, f"k={k}, {len(keep)} features"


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


def _record_extra(case, i, pi, qids, qtok, n):
    text = case.records[i]
    twins = _memo("twins", case)
    f = {"qshare": len(set(tokens(text)) & qtok), "qid": len(set(_IDS.findall(text)) & qids),
         "fields": len(text.split(" / ")), "lines": text.count("\n") + 1,
         "twin": max((twins.get(x, 0) for x in _IDS.findall(text)), default=0)}
    if pi is not None:
        f["inpos"] = int(i == pi)
        f["adjpos"] = abs(i - pi) / max(n - 1, 1)
    for tok in set(tokens(text)):
        f[f"tok:{tok}"] = 1
    f.update(_memo("hdr", case)[1][i])
    subject = _header_ids(text)[:1]
    if subject:
        f.update(_memo("graph", case)[1].get(subject[0], {}))
        f.update(_memo("vranks", case).get(subject[0], {}))
    return f


def record_rows(case):
    """Per-record surface features for REF-list fields: (ref, features) in prompt order."""
    types = [source_type(t) for t in case.records]
    n = len(case.records)
    pi, qids, qtok = positional(case), question_ids(case), set(tokens(case.question))
    vals = [_plain_values(t, qids) for t in case.records]
    neg = [bool(_NEGATION.search(t.split(" / ")[-1])) for t in case.records]
    out = []
    for i, ref in enumerate(case.refs):
        f = {"first": i / max(n - 1, 1), "ref": _rank(int(ref), [int(r) for r in case.refs]),
             "words": len(tokens(case.records[i])), "neg": int(neg[i]), f"type:{types[i]}": 1,
             "shares": sum(bool(vals[i] & vals[j]) for j in range(n) if j != i)}
        if case.positions:
            f["pos"] = case.positions[i] / 100
            f["centre"] = -abs(case.positions[i] - 50) / 50
        f.update(_record_extra(case, i, pi, qids, qtok, n))
        out.append((ref, f))
    return out


def candidate_pattern(case, key):
    """The candidate pattern of a copied answer, read from one (tuning) case: (kind, pattern,
    numeric key), or None. See candidates(..., like=...)."""
    value, kind = case.expected[key], case.kinds[key]
    if kind == "refs":
        return ("refs", None, None) if value and "," not in value else None
    if kind != "fact" or value in ("UNKNOWN", "NONE"):
        return None
    pattern, numkey = _pattern(value, "\n".join(case.records))
    return ("fact", pattern, numkey) if pattern else None


def candidates(case, key, like=None):
    """[(candidate, is_expected, features)] for a copied answer, or None if the field is not one.

    A copied answer is an id or number stated in the records (fact), or a single REF (refs).
    Positions are observable (where the record sits in the context); the requested depth is not.
    With ``like`` (a candidate_pattern of a tuning case), the pattern comes from it and never
    from this case's answer, so a predictor can use the list."""
    value, kind = case.expected[key], case.kinds[key]
    types = [source_type(t) for t in case.records]
    n = len(case.records)
    pi, qids, qtok = positional(case), question_ids(case), set(tokens(case.question))
    vals = [_plain_values(t, qids) for t in case.records]
    neg = [bool(_NEGATION.search(t.split(" / ")[-1])) for t in case.records]
    words = [len(tokens(t)) for t in case.records]
    if case.refs and ((like is None and kind == "refs" and value and "," not in value)
                      or (like is not None and like[0] == "refs")):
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
            f.update(_record_extra(case, i, pi, qids, qtok, n))
            f.update(_record_corroboration(case, i))
            items.append((ref, ref == value, f))
        return items
    if like is None and (kind != "fact" or value in ("UNKNOWN", "NONE")):
        return None
    if like is not None and like[0] != "fact":
        return None
    text = "\n".join(case.records)
    pattern, numkey = _pattern(value, text) if like is None else like[1:]
    if pattern is None:
        return None
    mentions = defaultdict(list)       # candidate -> record indices, in prompt order
    for i, t in enumerate(case.records):
        for m in re.finditer(pattern, t):
            c = m.group(1) if m.groups() else m.group(0)
            if re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", case.question):
                continue
            mentions[c].append(i)
    if (like is None and value not in mentions) or len(mentions) < (2 if like is None else 1):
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
        if pi is not None:
            f["inpos"] = int(pi in ix)
            f["adjpos"] = min(abs(i - pi) for i in ix) / max(n - 1, 1)
        twins = _memo("twins", case)
        f["twin"] = twins.get(c, 0)
        f["twinmin"] = int(twins.get(c, 0) == min(twins.get(o, 0) for o in mentions))
        f["qshare"] = max(len(set(tokens(case.records[i])) & qtok) for i in ix)
        f["qid"] = max(len(set(_IDS.findall(case.records[i])) & qids) for i in ix)
        f["fields"] = max(len(case.records[i].split(" / ")) for i in ix)
        f["lines"] = max(case.records[i].count("\n") + 1 for i in ix)
        hper = _memo("hdr", case)[1]
        for k in {k for i in ix for k in hper[i]}:
            f[k] = min(hper[i].get(k, 0) for i in ix)
        f.update(_memo("graph", case)[1].get(c, {}))
        f.update(_memo("vranks", case).get(c, {}))
        # Corroboration (ladder-11): how many records state the candidate as written (a number
        # in any field, or the id). Whether those records name an id of the question is the
        # question-overlap family's (qid), not this one's: for a copied value it is the retrieval.
        f["corr:raw"] = sum(1 for t in case.records if re.search(rf"(?<![\w.-]){re.escape(c)}(?![\w.-])", t))
        for i in ix:
            f[f"type:{types[i]}"] = 1
            for tok in set(tokens(case.records[i])):
                f[f"tok:{tok}"] = 1
        out.append((c, c == value, f))
    # Odd one out: a feature value no other candidate has.
    for name in ("freq", "ntypes", "ref", "qshare", "fields", "words", "lines", "twin"):
        counts = Counter(f.get(name) for _, _, f in out)
        for _, _, f in out:
            f[f"unique:{name}"] = int(counts[f.get(name)] == 1)
    return out


def _record_corroboration(case, i):
    """Corroboration of one record (ladder-11): how many other records repeat one of its numbers as
    written."""
    mine = {v for _, v in raw_numbers(case.records[i])}
    return {"corr:rep": sum(1 for j, t in enumerate(case.records) if j != i and mine & {v for _, v in raw_numbers(t)})}


VALUE_FAMILY = {"corr": "corroboration", "mag": "magnitude", "freq": "frequency", "freqrank": "frequency", "cooc": "co-occurrence",
                "shares": "co-occurrence", "first": "position/order", "last": "position/order",
                "ref": "position/order", "pos": "position/order", "centre": "position/order",
                "inpos": "position/order", "adjpos": "position/order", "words": "length", "fields": "length",
                "lines": "length", "neg": "negation", "ntypes": "source types", "type": "source types",
                "qshare": "question overlap", "qid": "question overlap", "tok": "lexical", "unique": "co-occurrence",
                "twin": "id pattern", "twinmin": "id pattern", "hdr": "record headers", "hdrid": "record headers",
                "hdrfield": "record headers", "hdrpair": "record headers", "g": "graph", "vrank": "magnitude",
                "vmid": "magnitude", "vcross": "magnitude"}


def value_family(name):
    return VALUE_FAMILY[name.split(":", 1)[0]]


QUESTION = "question overlap"


# Families that read the question: question overlap (its ids matched to the records) and
# traversal (hops counted from the ids it names). A question-blind predictor drops both.
# Families that read the question and are exempt where they retrieve a copied value. Traversal and
# projection also read the question's ids but are gated everywhere (review of ladder-9, B1), so
# they are part of "all features".
QUESTION_ANCHORED = ("question overlap",)


def no_question(f):
    """Case features without the families that read the question (QUESTION_ANCHORED)."""
    return {k: v for k, v in f.items() if FAMILY_OF[k.split(":", 1)[0]] not in QUESTION_ANCHORED}


def no_question_value(f):
    """Candidate or record features without the question-overlap family."""
    return {k: v for k, v in f.items() if value_family(k) != QUESTION}


def _strip_cands(cands, question):
    return cands if question or cands is None else [(c, ok, no_question_value(f)) for c, ok, f in cands]


def _top(scored):
    """Candidates tied at the top score: [(value, is_expected)]. ``scored``: [(score, value, ok)]."""
    top = max(v for v, _, _ in scored)
    return [(c, ok) for v, c, ok in scored if abs(v - top) < 1e-12]


def _expected(tied):
    return sum(ok for _, ok in tied) / len(tied)


def _choose(tied):
    """A deterministic pick among tied candidates that does not depend on which one is right."""
    return min(tied, key=lambda t: str(t[0]))[0]


def fit_rank_rule(train, allowed=None):
    """Best argmax/argmin/within-type rule on the tuning candidate lists. Returns (top, desc):
    top(cands) gives the tied candidates the rule picks."""
    names = sorted({k for cands in train for _, _, f in cands for k in f if allowed is None or allowed(k)})
    rules = []
    for k in names:
        if k.startswith(("type:", "tok:", "unique:")) or k in ("inpos",):
            rules.append((f"uniform within {k}", lambda c, k=k: _top([(float(bool(f.get(k))), v, ok)
                                                                        for v, ok, f in c])))
        if not k.startswith(("type:", "tok:")):
            rules += [(f"argmax {k}", lambda c, k=k: _top([(f.get(k, 0), v, ok) for v, ok, f in c])),
                      (f"argmin {k}", lambda c, k=k: _top([(-f.get(k, 0), v, ok) for v, ok, f in c]))]
    if not rules:
        return None, ""
    name, fn = max(rules, key=lambda r: (sum(_expected(r[1](c)) for c in train), r[0]))
    return fn, name


def rank_rule(train, test, allowed=None):
    fn, name = fit_rank_rule(train, allowed)
    if fn is None:
        return None, ""
    return sum(_expected(fn(c)) for c in test) / len(test), name


def fit_ranker(train, epochs=20, rate=0.2, l2=1e-3, seed=0):
    """Logistic regression over candidate features; top(cands) gives the best-scored ones."""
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

    def top(cands):
        return _top([(score([(index[k], v) for k, v in f.items() if k in index]), c, ok) for c, ok, f in cands])
    return top, f"{len(names)} features"


def ranker(train, test, epochs=20, rate=0.2, l2=1e-3, seed=0):
    top, desc = fit_ranker(train, epochs, rate, l2, seed)
    return sum(_expected(top(c)) for c in test) / len(test), desc


def fit_boost_ranker(train, rounds=40):
    """AdaBoost over candidate features (is this candidate the answer?); top picks the best."""
    xs = [f for cands in train for _, _, f in cands]
    ys = [1 if ok else -1 for cands in train for _, ok, _ in cands]
    model = _boost(_select(_columns(xs), ys), ys, rounds)

    def top(cands):
        return _top([(_boost_score(model, f), c, ok) for c, ok, f in cands])
    return top, f"{len(model)} rounds"


def _select(cols, ys, top=400):
    if len(cols) <= top:
        return cols
    half = 0.5 * sum(ys)
    return sorted(cols, key=lambda c: (-abs(sum(ys[i] for i in c[2]) - half), c[0], c[1]))[:top]


# --- REF lists -------------------------------------------------------------------------------

def _record_feats(case, question):
    return [(ref, f if question else no_question_value(f)) for ref, f in _memo("rows", case)]


def _list_predictor(tuning, key, learner, question=False):
    """Fit a per-record learner on the tuning cases (is this record's REF in the list?)."""
    rows = [(f, ref in set(c.expected[key].split(","))) for c in tuning for ref, f in _record_feats(c, question)]
    if learner == "stump":
        predict, desc = fit_stump(rows)
    elif learner == "boost":
        predict, desc = fit_boost(rows, rounds=40)
    else:
        predict, desc = fit_logistic(rows, epochs=8)

    def fn(case):
        return ",".join(sorted((ref for ref, f in _record_feats(case, question) if predict(f)), key=int))
    return fn, desc


LIST_LEARNERS = ("stump", "logistic")


# --- structural features (ladder-8) ----------------------------------------------------------
# Review of ladder-7: hand-written rules kept finding shortcuts that no surface family measured: a
# record header duplicated only in the control (B1), a build that appears once among production
# records (I1), naive aggregation readings (B2) and the longest path of an unrelated dependency
# chain (I2). These families enumerate each kind systematically instead of one rule at a time.
#
# Record headers: a header's columns are its words, field by field ("1.0" is the first word of
# the second " / " field). Records of one type and column count form a group; for every
# projection of the group's varying columns onto one or two of them (and onto all of them), the
# multiset of projected tuples gives how many tuples appear twice or more and the largest
# multiplicity. Across every header: how many identifiers of each kind appear once, twice or
# more, and the same for id-bearing fields and for (preceding word, identifier) pairs.
#
# Graph: an edge goes from a header's first identifier (its subject; tickets excluded) to every
# other identifier of the header, labelled by up to two words before it ("runtime deps",
# "uses profile", "owner"). Per label and over all labels ("*"): component sizes, the longest
# path of every component, degree sequences and the depth profile, each sorted so that no
# question is needed to read them.
#
# Aggregation readings: records with one subject identifier and one key=number field, some of
# which are corrections ("supersedes the <type> of <id>"), are read every naive way: every
# non-empty set of record types, each correction ignored, added, replacing the record it names
# or replacing every value of its subject, a per-subject reduction (min, max, first, last, sum,
# mean) and a selection (argmax, argmin). Each reading predicts the total, the selected subject
# and the records used; reading_rows fits the best one on the tuning cases.

_HDR_SUBSETS = 2


def _header_cols(text):
    fields = text.split("\n", 1)[0].split(" / ")
    return [(f"{j}.{k}", w) for j, f in enumerate(fields) for k, w in enumerate(f.split())]


def _header_groups(case):
    """{group name: [(record index, {column: value})]} over the case's records."""
    groups = defaultdict(list)
    for i, text in enumerate(case.records):
        cols = _header_cols(text)
        groups[f"{source_type(text)}#{len(cols)}"].append((i, dict(cols)))
    return groups


def _projections(members):
    """[(projection name, columns)] over the columns that vary within a group."""
    names = list(members[0][1])
    varying = [c for c in names if len({m[c] for _, m in members}) > 1]
    out = [("all", tuple(names))]
    for r in range(1, min(_HDR_SUBSETS, len(varying)) + 1):
        out += [("+".join(cols), cols) for cols in itertools.combinations(varying, r)]
    return out


def _header_ids(text):
    return [x for x in _IDS.findall(text.split("\n", 1)[0]) if not x.startswith("T-")]


def _id_contexts(case):
    """Per record: (ids, id-bearing fields, (preceding word, id) pairs) of its header."""
    out = []
    for text in case.records:
        fields = text.split("\n", 1)[0].split(" / ")
        ids = _header_ids(text)
        idfields = [f for f in fields if _IDS.search(f)]
        pairs = []
        for f in fields:
            words = f.split()
            pairs += [(words[k - 1] if k else "^", w) for k, w in enumerate(words) if _IDS.fullmatch(w.strip(",:"))]
        out.append((ids, idfields, pairs))
    return out


def header_structure(case):
    """(case features, per-record features) of the record-header family."""
    f = Counter()
    per = [dict() for _ in case.records]
    for name, members in _header_groups(case).items():
        if len(members) < 2:
            continue
        for pname, cols in _projections(members):
            tuples = Counter(tuple(m[c] for c in cols) for _, m in members)
            dup = sum(1 for v in tuples.values() if v > 1)
            if dup:
                f[f"hdr:{name}:{pname}:dup"] = dup
                f[f"hdr:{name}:{pname}:max"] = max(tuples.values())
            for i, m in members:
                per[i][f"hdr:{pname}"] = tuples[tuple(m[c] for c in cols)]
    ctx = _id_contexts(case)
    idmult = Counter(x for ids, _, _ in ctx for x in set(ids))
    fieldmult = Counter(x for _, fs, _ in ctx for x in set(fs))
    pairmult = Counter(x for _, _, ps in ctx for x in set(ps))
    for x, v in idmult.items():
        f[f"hdr:*:{shape(x) or '<id>'}:{min(v, 3)}"] += 1
    for name, mult in (("field", fieldmult), ("pair", pairmult)):
        f[f"hdr:*:{name}:dup"] = sum(1 for v in mult.values() if v > 1)
        f[f"hdr:*:{name}:max"] = max(mult.values(), default=0)
    for i, (ids, fs, ps) in enumerate(ctx):
        for x in ids:
            k = f"hdrid:{shape(x) or '<id>'}"
            per[i][k] = min(per[i].get(k, 99), idmult[x])
        per[i]["hdrfield"] = max((fieldmult[x] for x in fs), default=0)
        per[i]["hdrpair"] = max((pairmult[x] for x in ps), default=0)
    return f, per


def graph_edges(case):
    """[(subject, label, target, record index)] read from the record headers."""
    edges = []
    for i, text in enumerate(case.records):
        ids = _header_ids(text)
        if len(ids) < 2:
            continue
        subject = ids[0]
        for fld in text.split("\n", 1)[0].split(" / "):
            for m in _IDS.finditer(fld):
                x = m.group(0)
                if x == subject or x.startswith("T-"):
                    continue
                words = re.findall(r"[A-Za-z][A-Za-z_-]*", _IDS.sub(" ", fld[:m.start()]))
                edges.append((subject, " ".join(words[-2:]).lower() or "-", x, i))
    return edges


def _longest_from(node, out, cap=2000):
    """Longest simple path (in edges) starting at node."""
    best, budget = 0, [cap]

    def walk(n, seen, d):
        nonlocal best
        best = max(best, d)
        budget[0] -= 1
        if budget[0] <= 0:
            return
        for m in out.get(n, ()):
            if m not in seen:
                walk(m, seen | {m}, d + 1)
    walk(node, {node}, 0)
    return best


def _graph_shape(edges):
    """Per node: (in, out, longest path from it, longest path into it, component id); per
    component: (size, longest path)."""
    out, inn, nodes = defaultdict(set), defaultdict(set), set()
    for a, _, b, _ in edges:
        out[a].add(b)
        inn[b].add(a)
        nodes |= {a, b}
    comp, comps = {}, []
    for n in sorted(nodes):
        if n in comp:
            continue
        stack, members = [n], set()
        while stack:
            x = stack.pop()
            if x in members:
                continue
            members.add(x)
            stack += list(out[x] | inn[x])
        for x in members:
            comp[x] = len(comps)
        comps.append(members)
    down = {n: _longest_from(n, out) for n in nodes}
    up = {n: _longest_from(n, inn) for n in nodes}
    node = {n: (len(inn[n]), len(out[n]), down[n], up[n], comp[n]) for n in nodes}
    cinfo = [(len(m), max(down[x] for x in m)) for m in comps]
    return node, cinfo


def graph_structure(case):
    """(case features, {node: features}) of the graph family."""
    edges = graph_edges(case)
    f, per = Counter(), defaultdict(dict)
    if not edges:
        return f, per
    labels = sorted({lab for _, lab, _, _ in edges})
    for lab in [*labels, "*"]:
        node, cinfo = _graph_shape([e for e in edges if lab == "*" or e[1] == lab])
        key = f"graph:{lab}"
        f[f"{key}:ncomp"] = len(cinfo)
        for j, v in enumerate(sorted((s for s, _ in cinfo), reverse=True)[:5]):
            f[f"{key}:comp:{j}"] = v
        for j, v in enumerate(sorted((p for _, p in cinfo), reverse=True)[:5]):
            f[f"{key}:path:{j}"] = v
        for j, v in enumerate(sorted((x[1] for x in node.values()), reverse=True)[:5]):
            f[f"{key}:out:{j}"] = v
        for j, v in enumerate(sorted((x[0] for x in node.values()), reverse=True)[:5]):
            f[f"{key}:in:{j}"] = v
        f[f"{key}:sources"] = sum(1 for x in node.values() if x[0] == 0)
        f[f"{key}:sinks"] = sum(1 for x in node.values() if x[1] == 0)
        for x in node.values():
            f[f"{key}:depth:{x[2]}"] += 1
        for n, (i, o, d, u, c) in node.items():
            size, path = cinfo[c]
            per[n].update({f"g:{lab}:in": i, f"g:{lab}:out": o, f"g:{lab}:down": d, f"g:{lab}:up": u,
                           f"g:{lab}:comp": size, f"g:{lab}:comppath": path})
    return f, per


def traversal_features(case):
    """Traversal family (ladder-9; review of ladder-8, I1): k-hop and degree readers anchored on
    the ids the question names, in the order it names them. For each edge label (and all labels
    together) and each named id: how many components lie within k = 1 and 2 hops below it (its
    dependents) and above it (its dependencies), its own in- and out-degree, and the largest in- and
    out-degrees among the components one hop away. Three hops are the intended reasoning of
    impact, so traversals stop at two; intersections of two ids' neighbourhoods (meeting in the
    middle, which covers the path) are left out for the same reason."""
    f = Counter()
    edges = graph_edges(case)
    if not edges:
        return f
    named = []
    for x in _IDS.findall(case.question):
        if not x.startswith("T-") and x not in named:
            named.append(x)
    labels = sorted({lab for _, lab, _, _ in edges})
    for lab in [*labels, "*"]:
        out, inn = defaultdict(set), defaultdict(set)
        for a, l_, b, _ in edges:
            if lab in ("*", l_):
                out[a].add(b)
                inn[b].add(a)
        for qi, q in enumerate(named[:3]):
            key = f"trav:{lab}:q{qi}"
            f[f"{key}:in"], f[f"{key}:out"] = len(inn[q]), len(out[q])
            for direction, adj in (("down", inn), ("up", out)):
                seen, frontier = set(), {q}
                for k in (1, 2):
                    frontier = {y for x in frontier for y in adj[x]} - seen - {q}
                    seen |= frontier
                    f[f"{key}:{direction}{k}"] = len(seen)
                hop1 = adj[q]
                for j, v in enumerate(sorted((len(inn[x]) for x in hop1), reverse=True)[:2]):
                    f[f"{key}:{direction}1in:{j}"] = v
                for j, v in enumerate(sorted((len(out[x]) for x in hop1), reverse=True)[:2]):
                    f[f"{key}:{direction}1out:{j}"] = v
    return f


def question_named(case):
    """The ids the question names, in order, without its ticket."""
    named = []
    for x in _IDS.findall(case.question):
        if not x.startswith("T-") and x not in named:
            named.append(x)
    return named


def projection_features(case):
    """Projection family (ladder-10; review of ladder-9, B1): one-dimensional projections of the
    records that mention each id the question names (up to three), and of the records that mention
    two of them. For each such set: how many records, how many of them hold each token (identifiers
    reduced to their kind, numbers to <num>), and how many distinct other identifiers of each kind
    they name, split into question ids and others. A reading that decides from one projection of
    the asked entity's records (ladder-9 conflict_gap: the asked build's records name another
    component, or name the component once) is a shortcut, so these rows are gated for every
    family. Joint readings of one record (this record is production AND states queue_depth) are
    the intended reasoning and are left out."""
    f = Counter()
    named = question_named(case)[:3]
    if not named:
        return f
    qset = set(named)
    ids = [{x for x in _IDS.findall(text) if not x.startswith("T-")} for text in case.records]
    toks = [set(tokens(text)) for text in case.records]

    def project(key, key_ids, members):
        f[f"{key}:n"] = len(members)
        for i in members:
            for w in toks[i]:
                f[f"{key}:tok:{w}"] += 1
        others = set().union(*(ids[i] for i in members)) - set(key_ids)
        f[f"{key}:coq"] = len(others & qset)
        for x in others - qset:
            f[f"{key}:co:{shape(x) or '<id>'}"] += 1

    for qi, q in enumerate(named):
        project(f"proj:q{qi}", (q,), [i for i, s in enumerate(ids) if q in s])
    for qi in range(len(named)):
        for qj in range(qi + 1, len(named)):
            pair = (named[qi], named[qj])
            project(f"proj:q{qi}q{qj}", pair, [i for i, s in enumerate(ids) if set(pair) <= s])
    criterion = CRITERION_PROJECTIONS.get(re.sub(r"(_gap|_plain)$", "", case.group.split("+")[0]))
    if criterion:
        f = Counter({k: v for k, v in f.items() if not criterion.fullmatch(k)})
    return f


_NUMBER = re.compile(r"(?<![\w.-])(?:([A-Za-z_][A-Za-z0-9_]*)=)?(\d+)(?![\w.-])")


def raw_numbers(text):
    """Every number of a record as written, before tokens() reduces it to <num>: [(key, value)]
    with the key of a key=value field, or "" for a number in prose. Identifiers (node-1a2b3c, r12,
    T-...) and dates are not numbers here."""
    return [(k or "", int(v)) for k, v in _NUMBER.findall(text)]


def _repeat_profile(f, key, values, holders, skip=()):
    """Rows for how many other records repeat each (field, value) of a set of records."""
    hist = Counter()
    reps = []
    for field_key, value, own in values:
        n = sum(1 for j, held in enumerate(holders) if j not in own and j not in skip and value in held)
        reps.append(n)
        hist[min(n, 4)] += 1
        f[f"{key}:k:{field_key}:rep"] += n
        f[f"{key}:k:{field_key}:max"] = max(f[f"{key}:k:{field_key}:max"], n)
        f[f"{key}:k:{field_key}:seen"] += n > 0
        f[f"{key}:k:{field_key}:unseen"] += n == 0
    f[f"{key}:values"] = len(values)
    if reps:
        f[f"{key}:max"] = max(reps)
        f[f"{key}:min"] = min(reps)
        f[f"{key}:sum"] = sum(reps)
        f[f"{key}:seen"] = sum(1 for n in reps if n)
        f[f"{key}:unseen"] = sum(1 for n in reps if not n)
    for n, c in hist.items():
        f[f"{key}:h{n}"] = c


def corroboration_features(case):
    """Corroboration family (ladder-11; review of ladder-10, B1 and B2): how many other records
    repeat a value, computed on the numbers as written (before they are reduced to <num>). For
    each id the question names (up to three): each number the records naming it state, with how
    many other records (any record, and records that do not name the id) repeat that number, per
    key=value field and overall, as counts, maxima and a histogram. For every number of the
    context: the same histogram (the candidates' corroboration). A reading such as "answer the
    asked build's value only if a report or the manual repeats it" (ladder-10 conflict_gap) or
    "the asked build's raw value appears in a report" (ladder-10 consolidate_gap) is one of these
    rows, so they are gated for every family."""
    f = Counter()
    nums = [raw_numbers(text) for text in case.records]
    held = [{v for _, v in ns} for ns in nums]
    ids = [{x for x in _IDS.findall(text) if not x.startswith("T-")} for text in case.records]
    # Every number of the context, by how many records state it.
    count = Counter(v for h in held for v in h)
    for v, c in count.items():
        f[f"corr:all:h{min(c - 1, 4)}"] += 1
    f["corr:all:maxrep"] = max(count.values(), default=1) - 1
    keyed = Counter((k, v) for ns in nums for k, v in set(ns))
    for (k, v), c in keyed.items():
        f[f"corr:allk:{k}:h{min(c - 1, 4)}"] += 1
    for qi, q in enumerate(question_named(case)[:3]):
        members = [i for i, s in enumerate(ids) if q in s]
        values = []
        for i in members:
            for k, v in sorted(set(nums[i])):
                values.append((k, v, {i}))
        _repeat_profile(f, f"corr:q{qi}", values, held)
        # Repeats only in records that do not name the id (reports, manuals, other entities).
        _repeat_profile(f, f"corr:q{qi}:out", values, held, skip=set(members))
        # The same per value of the asked records, collapsed over records that state it twice.
        distinct = {}
        for k, v, own in values:
            distinct.setdefault((k, v), set()).update(own)
        _repeat_profile(f, f"corr:q{qi}:d", [(k, v, own) for (k, v), own in distinct.items()], held)
    return f


# Projections that are the question's own rule, per base family: {family: compiled pattern of
# projection feature names}. A caller declares them (tests/test_ladder_shallow.py lists the
# ladder's, each with a sanity row that scores it); they are left out of the features, so they
# are never counted as a shortcut, and nothing else is.
CRITERION_PROJECTIONS = {}


def value_ranks(case):
    """Per-subject value-rank features (ladder-9; review of ladder-8, B1): {subject id: features}.
    For every record type and numeric key that states values of two or more subjects: the rank of
    the subject's value among them (vrank), whether it is the median (vmid), and the rank of the
    subject's value of one type among the values of each other type (vcross: e.g. where a node's
    correction falls among the release values). Subjects are the first id of a header."""
    groups = defaultdict(dict)
    for text in case.records:
        header = text.split("\n", 1)[0]
        ids, nums = _header_ids(header), _VALUE.findall(header)
        if ids and len(nums) == 1:
            groups[(source_type(text), nums[0][0])].setdefault(ids[0], int(nums[0][1]))
    per = defaultdict(dict)
    for (typ, k), vals in groups.items():
        if len(vals) < 2:
            continue
        ordered = sorted(vals.values())
        for subj, v in vals.items():
            per[subj][f"vrank:{typ}:{k}"] = _rank(v, ordered)
            per[subj][f"vmid:{typ}:{k}"] = int(len(ordered) % 2 == 1 and v == ordered[len(ordered) // 2])
    for (typ, k), vals in groups.items():
        for (typ2, k2), vals2 in groups.items():
            if k2 != k or typ2 == typ or len(vals2) < 2:
                continue
            for subj, v in vals.items():
                per[subj][f"vcross:{typ}>{typ2}:{k}"] = sum(v > w for w in vals2.values()) / len(vals2)
    return per


_SUPERSEDES = re.compile(r"supersedes the (.+?) of (" + _IDS.pattern + ")")


def _aggregation_records(case):
    """[(index, ticket, type, subject, value, corrects)] or None when the case has no such records."""
    out, keys = [], Counter()
    for i, text in enumerate(case.records):
        header = text.split("\n", 1)[0]
        nums = _VALUE.findall(header)
        ids = _header_ids(header)
        if len(nums) != 1 or not ids:
            continue
        keys[nums[0][0]] += 1
        m = _SUPERSEDES.search(header)
        ticket = next(iter(re.findall(r"T-[0-9A-F]{8}", header)), "")
        out.append((i, ticket, source_type(text), ids[0], int(nums[0][1]), (m[1], m[2]) if m else None, nums[0][0]))
    if not keys or keys.most_common(1)[0][1] < 4:
        return None
    key = keys.most_common(1)[0][0]
    out = [r[:6] for r in out if r[6] == key]
    return out if any(r[5] for r in out) else None


REDUCTIONS = ("min", "max", "first", "last", "sum", "mean")


def readings(case):
    """{reading: (total, {selection: [tied subjects]}, used REFs, {subject: REFs of its records})}
    over every naive reading. The records of a selected subject are given only for readings that
    handle every correction the same way: a reading that treats a release correction unlike a
    debug one has read which correction supersedes a release report, which is the intended
    retrieval of the superseded report, not a shortcut to it.

    A reading keeps a non-empty set of record types, handles each correction (ignored, added as
    another value, replacing the record it names, or replacing every value of its node; with two
    corrections also "apply only the smaller one" or "only the larger one", replacing its node),
    reduces each subject's values (REDUCTIONS) and sums them or selects a subject: argmax, argmin,
    median and every k-th value (rank0 is the smallest). Comparisons between corrections, median
    and k-th selections: ladder-9, review of ladder-8, B1."""
    recs = _aggregation_records(case)
    if not recs:
        return {}
    qtickets = set(re.findall(r"T-[0-9A-F]{8}", case.question))
    plain = [r for r in recs if not r[5]]
    fixes = sorted((r for r in recs if r[5]), key=lambda r: (r[5][0], r[0]))   # by the type they supersede
    types = sorted({r[2] for r in plain})
    scopes = ["all"] + (["ticket"] if len({r[1] for r in recs}) > 1 and qtickets else [])
    choices_all = list(itertools.product(("ignore", "add", "named", "node"), repeat=len(fixes)))
    if len(fixes) == 2:
        choices_all += [("smaller",) * 2, ("larger",) * 2]
    out = {}
    for scope in scopes:
        inscope = (lambda r: True) if scope == "all" else (lambda r: r[1] in qtickets)
        for k in range(1, len(types) + 1):
            for chosen in itertools.combinations(types, k):
                base = [r for r in plain if r[2] in chosen and inscope(r)]
                reports = defaultdict(list)
                for r in base:
                    reports[r[3]].append(case.refs[r[0]] if case.refs else "")
                reports = {subj: ",".join(sorted(v, key=lambda x: int(x) if x else 0)) for subj, v in reports.items()}
                for choices in choices_all:
                    vals = [(r[0], r[3], r[4]) for r in base]
                    for fix, how in zip(fixes, choices):
                        if how in ("smaller", "larger"):
                            pick = (min if how == "smaller" else max)(fixes, key=lambda r: (r[4], r[0]))
                            if fix is not pick:
                                continue
                            how = "node"
                        if how == "ignore" or not inscope(fix):
                            continue
                        if how == "named":
                            vals = [v for v in vals
                                    if not (source_type(case.records[v[0]]) == fix[5][0] and v[1] == fix[5][1])]
                        elif how == "node":
                            vals = [v for v in vals if v[1] != fix[3]]
                        vals.append((fix[0], fix[3], fix[4]))
                    vals.sort()
                    by = defaultdict(list)
                    for i, s_, v in vals:
                        by[s_].append((i, v))
                    if not by:
                        continue
                    for red in REDUCTIONS:
                        reduced, used = {}, []
                        for s_, items in by.items():
                            vs = [v for _, v in items]
                            if red in ("sum", "mean"):
                                reduced[s_] = sum(vs) / (len(vs) if red == "mean" else 1)
                                used += [i for i, _ in items]
                            else:
                                pick = dict(min=min, max=max)[red](items, key=lambda t: t[1]) if red in ("min", "max") \
                                    else items[0 if red == "first" else -1]
                                reduced[s_] = pick[1]
                                used.append(pick[0])
                        total = sum(reduced.values())
                        ordered = sorted(reduced.values())
                        sel = dict(argmax=sorted(s_ for s_, v in reduced.items() if v == ordered[-1]),
                                   argmin=sorted(s_ for s_, v in reduced.items() if v == ordered[0]),
                                   median=sorted(s_ for s_, v in reduced.items() if v == ordered[len(ordered) // 2]))
                        for j, value in enumerate(ordered):
                            sel[f"rank{j}"] = sorted(s_ for s_, v in reduced.items() if v == value)
                        fixed = ",".join(f"{fx[5][0]} fix {how}" for fx, how in zip(fixes, choices)) or "-"
                        name = f"{scope} / {'+'.join(chosen)} / {fixed} / {red}"
                        out[name] = (str(int(total)) if float(total).is_integer() else f"{total:.1f}", sel,
                                     ",".join(sorted({case.refs[i] for i in used}, key=int)) if case.refs else "",
                                     reports if len(set(choices)) <= 1 else {})
    return out


def _reading_predictions(case):
    """{(reading, output): [tied predictions]}. Outputs: total, every selection (a subject), the
    records of the reading's types of each selected subject ("<selection> report", e.g. the
    release report of the median node), the REFs used, and, once per case, the subject of the
    smaller and of the larger correction and their records of each type ("corrections")."""
    out = {}
    for name, (total, sel, used, reports) in _memo("readings", case).items():
        out[(name, "total")] = [total]
        for key, subjects in sel.items():
            out[(name, key)] = subjects
            out[(name, f"{key} report")] = [reports[x] for x in subjects if x in reports]
        out[(name, "refs")] = [used]
    recs = _aggregation_records(case) or []
    fixes = sorted((r for r in recs if r[5]), key=lambda r: (r[4], r[0]))
    if len(fixes) >= 2:
        for label, fx in (("smaller", fixes[0]), ("larger", fixes[-1])):
            out[("corrections", f"{label} correction node")] = [fx[3]]
            for typ in sorted({r[2] for r in recs if not r[5]}):
                refs_ = [case.refs[r[0]] for r in recs if not r[5] and r[2] == typ and r[3] == fx[3]] if case.refs else []
                if refs_:
                    out[("corrections", f"{typ} of the {label} correction node")] = [",".join(sorted(refs_, key=int))]
    return out


def reading_rows(tuning, reserved):
    """Rows of the aggregation-reading family for every field some reading predicts. The
    reading is chosen on the tuning cases; readings exact on every tuning case are the intended
    reading up to equivalence (e.g. how a correction of a filtered-out record is handled) and are
    reported as a sanity row instead. A second row gives the best reading on the scored cases
    themselves (post hoc, so biased upward)."""
    if not reserved or not _memo("readings", reserved[0]):
        return []
    group = reserved[0].group
    out = []
    for key, kind in reserved[0].kinds.items():
        if kind not in ("fact", "computed", "refs"):
            continue

        def score(cases, rk):
            tot = 0.0
            for c in cases:
                preds = _memo("readpred", c).get(rk, [])
                tot += (sum(p == c.expected[key] for p in preds) / len(preds)) if preds else 0.0
            return tot / len(cases)

        names = sorted({rk for c in tuning for rk in _memo("readpred", c)})
        fitted = [(score(tuning, rk), rk) for rk in names]
        if not fitted or max(s for s, _ in fitted) == 0:
            continue
        intended = [rk for s, rk in fitted if s >= 1.0]
        naive = [(s, rk) for s, rk in fitted if s < 1.0]
        base = 0.5
        field = key
        if intended:
            out.append(Row(group, field, "aggregation readings: sanity (intended reading up to equivalence)",
                           score(reserved, intended[0]), 1.0, None, len(reserved),
                           f"{len(intended)} equivalent: {' | '.join(map(str, intended[:3]))}"))
        if not naive:
            continue
        s_fit, rk = max(naive, key=lambda t: (t[0], str(t[1])))
        out.append(Row(group, field, "aggregation readings: best naive reading on the tuning cases",
                       score(reserved, rk), base, None, len(reserved), f"{rk[0]} -> {rk[1]} (tuning {s_fit:.2f})"))
        post = max((score(reserved, r), r) for _, r in naive)
        out.append(Row(group, field, f"aggregation readings: best of {len(naive)} naive (reading, output) pairs, "
                       "post hoc", post[0], base, None, len(reserved), f"{post[1][0]} -> {post[1][1]}"))
    return out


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
    chance: float           # None where no chance level is defined (exact REF lists, full answers)
    n: int
    detail: str = ""

    @property
    def interval(self):
        return wilson(round(self.score * self.n), self.n)

    @property
    def over(self):
        return self.score > self.base + LIMIT

    def over_by(self, margin):
        return self.score > self.base + margin


def _neighbours(train_x, test_x, k=7):
    """Indices of the k most similar tuning cases (cosine of log counts) for each reserved case."""
    df = Counter(f for x in train_x for f, v in x.items() if v)
    keep = {f for f, c in df.items() if 2 <= c <= len(train_x) - 2}

    def vec(x):
        v = {f: math.log1p(c) for f, c in x.items() if c and f in keep}
        norm = math.sqrt(sum(a * a for a in v.values())) or 1.0
        return {f: a / norm for f, a in v.items()}

    rows = [vec(x) for x in train_x]
    out = []
    for x in test_x:
        v = vec(x)
        sims = sorted(((sum(a * r.get(f, 0.0) for f, a in v.items()), -i) for i, r in enumerate(rows)), reverse=True)
        out.append([-i for _, i in sims[:k]])
    return out


def _vote(ys):
    votes = Counter(ys)
    top = max(votes.values())
    return next(y for y in ys if votes[y] == top)


class _Cache:
    """Per-group features, binary columns and neighbours, shared by every field."""

    def __init__(self, tuning, reserved):
        self.atrain = [_memo("features", c) for c in tuning]
        self.atest = [_memo("features", c) for c in reserved]
        # Learned baselines never see question overlap (see QUESTION rows in _label_rows).
        self.ftrain, self.ftest = [no_question(f) for f in self.atrain], [no_question(f) for f in self.atest]
        self._cols = self._nbrs = None

    @property
    def cols(self):
        if self._cols is None:
            self._cols = _columns(self.ftrain)
        return self._cols

    @property
    def nbrs(self):
        if self._nbrs is None:
            self._nbrs = _neighbours(self.ftrain, self.ftest)
        return self._nbrs


def _boost_labels(cols, train_y, rounds=60):
    labels = sorted(set(train_y))
    if len(labels) < 2:
        return lambda x: labels[0]
    models = []
    for label in (labels[1:] if len(labels) == 2 else labels):
        ys = [1 if y == label else -1 for y in train_y]
        models.append((label, _boost(_select(cols, ys), ys, rounds)))
    if len(labels) == 2:
        (label, m), = models
        return lambda x: label if _boost_score(m, x) > 0 else labels[0]
    return lambda x: max(models, key=lambda lm: _boost_score(lm[1], x))[0]


def _label_rows(group, key, train, test, cache=None):
    """``train``/``test``: (all features, label). Per-family rows use one family each; learned
    rows use every family except question overlap, which has its own rows: a reader that
    matches the question's ids to the records does the intended retrieval of every family."""
    base = Counter(y for _, y in test).most_common(1)[0][1] / len(test)
    chance = 1 / len({y for _, y in train + test})
    out = []
    for fam in FAMILIES:
        allowed = (lambda k, fam=fam: family_of(k) == fam)
        score, detail = stump(train, test, allowed)
        out.append(Row(group, key, f"{fam}: stump", score, base, chance, len(test), detail))
    score, detail = logistic(train, test)
    out.append(Row(group, key, f"{QUESTION}: logistic regression, all features with question overlap",
                   score, base, chance, len(test), detail))
    train = [(no_question(x), y) for x, y in train]
    test = [(no_question(x), y) for x, y in test]
    score, detail = lexicon(train, test, lambda k: family_of(k) == "lexical")
    out.append(Row(group, key, "lexical: OR-lexicon <= 3", score, base, chance, len(test), detail))
    score, detail = stump(train, test)
    out.append(Row(group, key, "learned: best stump, all features", score, base, chance, len(test), detail))
    score, detail = logistic(train, test)
    out.append(Row(group, key, "learned: logistic regression, all features", score, base, chance, len(test), detail))
    cols = cache.cols if cache else _columns([x for x, _ in train])
    predict = _boost_labels(cols, [y for _, y in train])
    out.append(Row(group, key, "learned: boosted stumps, all features", _score(predict, test), base, chance,
                   len(test), "60 rounds"))
    nbrs = cache.nbrs if cache else _neighbours([x for x, _ in train], [x for x, _ in test])
    ys = [y for _, y in train]
    knn = sum(_vote([ys[i] for i in nb]) == y for nb, (_, y) in zip(nbrs, test)) / len(test)
    out.append(Row(group, key, "learned: kNN (k=7), all features", knn, base, chance, len(test), "cosine"))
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
    out.append(Row(group, key, f"{QUESTION}: logistic ranker, all features with question overlap",
                   score, base, chance, len(test), detail))
    train, test = [_strip_cands(c, False) for c in train], [_strip_cands(c, False) for c in test]
    score, detail = ranker(train, test)
    out.append(Row(group, key, "learned: logistic ranker, all features", score, base, chance, len(test), detail))
    top, detail = fit_boost_ranker(train)
    out.append(Row(group, key, "learned: boosted ranker, all features",
                   sum(_expected(top(c)) for c in test) / len(test), base, chance, len(test), detail))
    return out


def _list_rows(group, key, tuning, reserved):
    truth = [c.expected[key] for c in reserved]
    base = Counter(truth).most_common(1)[0][1] / len(truth)
    out = []
    for learner in LIST_LEARNERS:
        fn, desc = _list_predictor(tuning, key, learner)
        score = sum(fn(c) == y for c, y in zip(reserved, truth)) / len(truth)
        out.append(Row(group, key, f"learned: per-record {learner}, exact list", score, base, None, len(truth), desc))
    return out


def _is_list(cases, key):
    return cases[0].kinds.get(key) == "refs" and any("," in c.expected[key] or not c.expected[key] for c in cases)


def audit(tuning, reserved, label_keys=None, max_labels=6, lists=True):
    """Rows for every answer field of a group of cases (all of the same family or pool).

    Decision fields, and computed fields with at most ``max_labels`` values, are labels;
    fact fields and single-REF fields are copied values; other REF fields are lists, scored as
    exact lists predicted record by record. ``tuning`` fits, ``reserved`` scores."""
    group = reserved[0].group
    keys = label_keys or list(reserved[0].expected)
    out = []
    cache = _Cache(tuning, reserved)
    for key in keys:
        kind = reserved[0].kinds.get(key, "decision")
        ys_train = [c.expected[key] for c in tuning]
        ys_test = [c.expected[key] for c in reserved]
        is_label = kind == "decision" or (kind == "computed" and len(set(ys_train)) <= max_labels)
        if is_label:
            if len(set(ys_test)) < 2:
                continue
            out += _label_rows(group, key, list(zip(cache.atrain, ys_train)), list(zip(cache.atest, ys_test)), cache)
            continue
        if _is_list(tuning + reserved, key):
            if lists:
                out += _list_rows(group, key, tuning, reserved)
            continue
        train = [c for c in (_memo("candidates", x, key) for x in tuning) if c]
        test = [c for c in (_memo("candidates", x, key) for x in reserved) if c]
        if len(test) >= max(10, len(reserved) // 4) and train:
            out += _value_rows(group, key, train, test)
    if label_keys is None:
        out += reading_rows(tuning, reserved)
    return out


def classify(tuning, reserved, label, group):
    """Rows for a binary split of pooled cases, e.g. _gap control vs positive case."""
    cache = _Cache(tuning, reserved)
    train = list(zip(cache.atrain, [label(c) for c in tuning]))
    test = list(zip(cache.atest, [label(c) for c in reserved]))
    return _label_rows(group, "control vs positive", train, test, cache)


# --- full answers ----------------------------------------------------------------------------

def _case_feats(case, question):
    f = _memo("features", case)
    return f if question else no_question(f)


def _gate(cases, test, question=False):
    """A case-level stump for ``test(case)`` (e.g. "the answer is UNKNOWN"), or None if it never holds."""
    ys = [bool(test(c)) for c in cases]
    if not any(ys):
        return None
    if all(ys):
        return lambda c: True
    predict, _ = fit_stump([(_case_feats(c, question), y) for c, y in zip(cases, ys)])
    return lambda c: predict(_case_feats(c, question))


_ABSENT = ("UNKNOWN", "NONE", "")
RETRIEVED = ("fact", "names", "refs")


def _field_predictors(tuning, key, max_labels=6, question=False):
    """Shortcut predictors for one field: [(name, fit)], fit(cases) -> predict(case) -> string.
    Predictors read only the records and the question; a copied value or list is first gated by
    a stump that predicts an absent answer (UNKNOWN, NONE or an empty list)."""
    kind = tuning[0].kinds.get(key, "decision")
    ys = [c.expected[key] for c in tuning]
    # Question overlap is exempt only where it retrieves a copied value or list (review of
    # ladder-9, B1): decisions, labels, computed values and the absent-answer gate never read it.
    retrieve = question and kind in RETRIEVED
    question = False
    if kind == "decision" or (kind == "computed" and len(set(ys)) <= max_labels):
        def label_fit(fitter):
            def fit(cases):
                predict, _ = fitter([(_case_feats(c, question), c.expected[key]) for c in cases])
                return lambda c: predict(_case_feats(c, question))
            return fit
        return [("stump", label_fit(fit_stump)), ("logistic", label_fit(fit_logistic)),
                ("boost", label_fit(fit_boost))]

    def gated(fit_value):
        def fit(cases):
            absent = _gate(cases, lambda c: c.expected[key] in _ABSENT, question)
            common = Counter(c.expected[key] for c in cases if c.expected[key] in _ABSENT).most_common(1)
            value = fit_value([c for c in cases if c.expected[key] not in _ABSENT])

            def predict(c):
                if absent is not None and absent(c):
                    return common[0][0]
                return value(c) if value else ""
            return predict
        return fit

    if _is_list(tuning, key):
        def list_fit(name):
            def fit(cases):
                if not cases:
                    return None
                return _list_predictor(cases, key, name, retrieve)[0]
            return fit
        return [(f"per-record {n}", gated(list_fit(n))) for n in LIST_LEARNERS]
    if kind == "names":
        def names_fit(cases):
            if not cases:
                return None
            shape_of = shape(cases[0].expected[key].split(",")[0]) or ""
            prefix = shape_of.strip("<>")

            def first_id(text):
                m = re.search(rf"(?<![\w-]){prefix}-[0-9a-f]{{6}}(?![\w-])", text)
                return m[0] if m else None
            rows = [(f, first_id(t) in set(c.expected[key].split(",")))
                    for c in cases for (_, f), t in zip(_record_feats(c, retrieve), c.records)]
            predict, _ = fit_logistic(rows, epochs=8)

            def fn(c):
                picked = {first_id(t) for (_, f), t in zip(_record_feats(c, retrieve), c.records) if predict(f)}
                picked -= {None}
                picked -= question_ids(c)
                return ",".join(sorted(picked))
            return fn
        return [("per-record logistic", gated(names_fit))]
    if kind in ("fact", "refs"):
        like = next((p for p in (candidate_pattern(c, key) for c in tuning) if p), None)
        if like is None:
            common = Counter(ys).most_common(1)[0][0]
            return [("constant", lambda cases: (lambda c: common))]

        def value_fit(fitter):
            def fit(cases):
                train = [_strip_cands(x, retrieve) for x in (_memo("candidates", c, key) for c in cases) if x]
                if not train:
                    return None
                top, _ = fitter(train)
                if top is None:
                    return None

                def predict(c):
                    cands = _strip_cands(_memo("candidates", c, key, like), retrieve)
                    return _choose(top(cands)) if cands else "UNKNOWN"
                return predict
            return fit
        return [("rank rule", gated(value_fit(fit_rank_rule))), ("ranker", gated(value_fit(fit_ranker))),
                ("boosted ranker", gated(value_fit(fit_boost_ranker)))]
    common = Counter(ys).most_common(1)[0][0]
    return [("constant", lambda cases: (lambda c: common))]


def full_answer(tuning, reserved, assess, group=None, field_bases=None, question=False):
    """Whole answers assembled from the best shortcut predictor of each field, then graded.

    Each field's predictor is chosen on the tuning cases (fit on one half, scored on the other)
    and refitted on all of them. ``assess(case, answer)`` returns (correct, grounded). The base
    is the smallest base rate among the critical fields (``field_bases``: field -> base), and at
    most the reserved rate of the tuning cases' most common decision tuple (ladder-11)."""
    group = group or reserved[0].group
    half = len(tuning) // 2
    fit_a, score_a = tuning[:half], tuning[half:]
    answers = [dict() for _ in reserved]
    chosen = {}
    for key in reserved[0].expected:
        options = _field_predictors(tuning, key, question=question)
        best = max(options, key=lambda o: (sum(str(o[1](fit_a)(c)) == c.expected[key] for c in score_a), o[0])) \
            if len(options) > 1 else options[0]
        predict = best[1](tuning)
        chosen[key] = best[0]
        for a, c in zip(answers, reserved):
            a[key] = str(predict(c))
    graded = [assess(c, a) for c, a in zip(reserved, answers)]
    base = min(field_bases.values()) if field_bases else 0.0
    if question and field_bases:
        # With question overlap the copied values are retrieved as intended, so the whole answer is
        # bounded by its least predictable field that is not retrieved.
        rest = [v for k, v in field_bases.items() if reserved[0].kinds.get(k) not in RETRIEVED]
        base = min(rest) if rest else base
    # The min of the field bases is an upper bound on a constant answer (review of ladder-10, M2):
    # the base is at most the rate of the most common decision tuple of the tuning cases, scored on
    # the reserved ones. It only ever lowers the base, so the gate only gets stricter.
    decisions = [k for k in reserved[0].expected if reserved[0].kinds.get(k, "decision") == "decision"]
    if field_bases and decisions:
        mode = Counter(tuple(c.expected[k] for k in decisions) for c in tuning).most_common(1)[0][0]
        base = min(base, sum(tuple(c.expected[k] for k in decisions) == mode for c in reserved) / len(reserved))
    detail = ", ".join(f"{k}: {v}" for k, v in chosen.items())
    n = len(reserved)
    tag = f"{QUESTION}: " if question else ""
    return [Row(group, "full answer", f"{tag}correct, best predictor per field", sum(c for c, _ in graded) / n,
                base, None, n, detail),
            Row(group, "full answer", f"{tag}correct and grounded, best predictor per field",
                sum(c and g for c, g in graded) / n, base, None, n, detail)]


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


def text_diff(a, b):
    """Lines of two rendered prompts that differ, as (removed, added) lists (difflib)."""
    import difflib
    la, lb = a.splitlines(), b.splitlines()
    removed, added = [], []
    for line in difflib.unified_diff(la, lb, lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        (removed if line.startswith("-") else added).append(line[1:])
    return removed, added


def table(rows):
    lines = ["| Group | Field | Rule | Score | 95% CI | Base | Chance | n |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lo, hi = r.interval
        chance = "n/a" if r.chance is None else f"{r.chance:.2f}"
        lines.append(f"| `{r.group}` | {r.field} | {r.rule} | {r.score:.2f} | {lo:.2f}-{hi:.2f} | {r.base:.2f} | "
                     f"{chance} | {r.n} |")
    return "\n".join(lines)
