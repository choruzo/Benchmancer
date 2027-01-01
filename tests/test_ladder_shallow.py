"""Shallow-rule battery for the LS-03 ladder.

Every rule reads only the rendered records and the question, like the real solvers in
test_ladder.py, but skips the reasoning each family is built to need. A rule that beats the
class base rate by more than LIMIT points on a base family or its _plain control is a bug
in the generator.

    python3 -m tests.test_ladder_shallow      # print the table used in docs/longserve-ladder.md

Rules:
- lexicon: the best OR-lexicon of up to three words for one label, fitted on half of the
  seeds and scored on the other half. Two views: every record, and only the records of
  hypotheses and reports (hypothesis phrasing).
- majority, first, last: for each copied value (pool, owner, max_node, value, commit,
  superseded), the candidate of the same shape that is mentioned most often (ties: first
  mention), first or last in prompt order.
- family rules: the asked test's position and r+1 status string in `regression`, the
  rejected-by-default rule for hypotheses and reports, "any runtime dependency" in `impact`,
  and the maximum without the correction in `aggregate`.

Base rates: for a decision, the share of its most frequent label. For a copied value, 0.5:
every value has one designed competitor (the staging pool, the staging value, another
commit, a decoy node or decision), so the reference is a coin flip between the two.
The chance level 1/candidates is reported too.
"""

import re
import sys
import unittest
from collections import Counter

from benchmancer import ladder as L

SEEDS = 300
LIMIT = 0.15
WORD = re.compile(r"[a-z][a-z'-]{2,}")


def rows(w):
    return [r["text"] for p, r in sorted((r["position"], r) for r in w.rows if r["ref"] in w.present)]


def words(texts):
    return {m for t in texts for m in WORD.findall(L.IDENT.sub(" ", t.lower()))}


def _lexicon(train, test):
    """train/test: [(features, label)]. Best OR-lexicon (<= 3 words) for one label, held out."""
    labels = Counter(y for _, y in train)
    vocab = [v for v, c in Counter(f for x, _ in train for f in x).items() if 0.05 < c / len(train) < 0.95]

    def fit(label, lex):
        rest = Counter(y for x, y in train if not x & lex) or labels
        other = rest.most_common(1)[0][0]
        return lambda x: label if x & lex else other

    def score(rule, data):
        return sum(rule(x) == y for x, y in data) / len(data)

    best, best_score = None, -1.0
    for label in labels:
        lex = set()
        for _ in range(3):
            cand = max(vocab, key=lambda v: (score(fit(label, lex | {v}), train), v), default=None)
            if cand is None or score(fit(label, lex | {cand}), train) <= score(fit(label, lex), train):
                break
            lex.add(cand)
        s = score(fit(label, lex), train)
        if s > best_score:
            best, best_score = fit(label, lex), s
    return score(best, test)


def _shape(value, text):
    if re.fullmatch(r"[a-z]+-[0-9a-f]{6}", value):
        return rf"\b{value.split('-')[0]}-[0-9a-f]{{6}}\b"
    if re.fullmatch(r"[0-9a-f]{7}", value):
        return r"\b[0-9a-f]{7}\b"
    if re.fullmatch(r"D-\d{4}", value):
        return r"\bD-\d{4}\b"
    if value.isdigit():
        key = re.search(rf"(\w+)={value}\b", text)
        return rf"\b{key[1]}=(\d+)\b" if key else None
    return None


def _values(w, key):
    text = "\n".join(rows(w))
    pattern = _shape(w.expected[key], text)
    if pattern is None:
        return None
    found = [m.group(1) if m.groups() else m.group(0) for m in re.finditer(pattern, text)]
    return found or None


def battery(seeds=SEEDS):
    """Return rows (family, rule, score, base, chance, n)."""
    out = []
    half = seeds // 2
    for base in L.BASES:
        for family in (base, base + "_plain"):
            worlds = [L.world(L.Task(family, s, 50)) for s in range(seeds)]
            kinds = worlds[0].kinds
            for key, kind in kinds.items():
                if kind == "decision":
                    labels = Counter(w.expected[key] for w in worlds[half:])
                    if len(labels) < 2:
                        continue
                    base_rate = labels.most_common(1)[0][1] / (seeds - half)
                    for view, pick in (("all records", lambda t: True),
                                       ("hypotheses and reports", lambda t: " hypothesis / " in t or " report" in t)):
                        data = [(words([t for t in rows(w) if pick(t)]), w.expected[key]) for w in worlds]
                        if view != "all records" and not any(x for x, _ in data):
                            continue
                        out.append((family, f"{key}: lexicon ≤3 words, {view}", _lexicon(data[:half], data[half:]),
                                    base_rate, 1 / len(labels), seeds - half))
                elif kind == "fact":
                    cases = [(w, _values(w, key)) for w in worlds if w.expected[key] not in (L.NONE, L.UNKNOWN)]
                    cases = [(w, v) for w, v in cases if v]
                    if not cases:
                        continue
                    chance = sum(1 / len(set(v)) for _, v in cases) / len(cases)
                    for rule, pick in (("majority", lambda v: max(Counter(v).items(),
                                                                  key=lambda kv: (kv[1], -v.index(kv[0])))[0]),
                                       ("first mentioned", lambda v: v[0]), ("last mentioned", lambda v: v[-1])):
                        score = sum(pick(v) == w.expected[key] for w, v in cases) / len(cases)
                        out.append((family, f"{key}: {rule}", score, max(0.5, chance), chance, len(cases)))
            out += _family_rules(family, worlds)
    return out


def _family_rules(family, worlds):
    base, out, n = L.Task(family, 1, 50).base, [], len(worlds)
    rate = lambda key: Counter(w.expected[key] for w in worlds).most_common(1)[0][1] / n
    if base == "regression":
        first = status = 0
        for w in worlds:
            t = w.prefix.split("\n")[0]
            test = re.search(r"test-[0-9a-f]{6}", w.question)[0]
            logs = [x for x in rows(w) if x.startswith(f"{t} / CI log / ")]
            first += ("REGRESSION" if re.search(r"(test-[0-9a-f]{6}):", logs[0])[1] == test else "PREEXISTING") \
                == w.expected["decision"]
            new = max(logs, key=lambda line: int(re.search(r"build r(\d+)", line)[1]))
            state = re.search(rf"{test}: (.*?)(?: / test-|$)", new)[1]
            status += ("REGRESSION" if state.startswith("FAILED") else "PREEXISTING") == w.expected["decision"]
        out += [(family, "decision: asked test first in its log", first / n, rate("decision"), 0.5, n),
                (family, "decision: r+1 status starts with FAILED", status / n, rate("decision"), 0.5, n)]
    if base in ("regression", "conflict"):
        kind = " hypothesis / " if base == "regression" else " report / "
        hits = sum(L.refs(*(r["ref"] for r in w.rows if r["ref"] in w.present and kind in r["text"]))
                   == w.expected["rejected"] for w in worlds)
        out.append((family, "rejected: every hypothesis or report", hits / n, 0.5, 0.5, n))
    if base == "impact":
        hits = 0
        for w in worlds:
            t = w.prefix.split("\n")[0]
            target = re.search(r"cmp-[0-9a-f]{6}", w.question)[0]
            hit = [m[1] for x in rows(w) for m in [re.match(rf"{t} / component (\S+) / runtime deps: ([^/]+?)(?: / .*)?$", x)]
                   if m and m[2] != "none" and m[1] != target and not re.search(r"/ (dev-only|removed) deps", x)]
            hits += ",".join(sorted(hit)) == w.expected["affected"]
        out.append((family, "affected: any runtime dependency", hits / n, 0.5, 0.5, n))
    if base == "aggregate":
        hits = 0
        for w in worlds:
            t = w.prefix.split("\n")[0]
            used = [(m[2] and int(m[2]), m[1]) for x in rows(w)
                    for m in [re.match(rf"{t} / release node report / (\S+) / used_mib=(\d+)$", x)] if m]
            hits += max(used)[1] == w.expected["max_node"]
        out.append((family, "max_node: maximum without the correction", hits / n, 0.5, 0.5, n))
    return out


def table(result):
    lines = ["| Family | Rule | Score | Base rate | Chance | Seeds |", "|---|---|---|---|---|---|"]
    for family, rule, score, base, chance, n in result:
        lines.append(f"| `{family}` | {rule} | {score:.2f} | {base:.2f} | {chance:.2f} | {n} |")
    return "\n".join(lines)


class ShallowBatteryTests(unittest.TestCase):
    def test_no_shallow_rule_beats_the_base_rate(self):
        result = battery()
        self.assertGreater(len(result), 60)
        over = [(f, r, round(s, 3), b) for f, r, s, b, _, _ in result if s > b + LIMIT]
        self.assertEqual(over, [])


if __name__ == "__main__":
    print(table(battery(int(sys.argv[1]) if len(sys.argv) > 1 else SEEDS)))
