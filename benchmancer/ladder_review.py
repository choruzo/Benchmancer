"""LS-03 hybrid explanation review: provisional judge records, a blinded stratified human
sample and agreement statistics. Offline only: nothing here calls a model or a server.

See docs/longserve-ladder-evaluation.md. The rules live in ladder-review-v1.json, whose
SHA-256 is pinned below and in the LS-03 freeze record.
"""

import copy
import json
import math
import random
import re
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from benchmancer import ladder as L

SPEC_PATH = Path(__file__).with_name("ladder-review-v1.json")
SPEC_ID = "ladder-review-1"
SPEC_SHA256 = "da1d94e13717cb0dbd979e06fe40feaab22c3d3ba0f88a6ce6a814520a410cab"
PROMPT_PATH = Path(__file__).with_name("ladder-judge-prompt-v1.txt")


def spec():
    raw = SPEC_PATH.read_bytes()
    if L.sha(raw) != SPEC_SHA256:
        raise ValueError("unexpected review spec digest")
    data = json.loads(raw)
    if data["review"] != SPEC_ID or data["protocol"] != L.VERSION or data["rubric"] != L.RUBRIC_ID:
        raise ValueError("incompatible review spec")
    if L.sha(PROMPT_PATH.read_bytes()) != data["judge"]["prompt_sha256"]:
        raise ValueError("unexpected judge prompt digest")
    return data


# --- judge (provisional) ----------------------------------------------------------------------------

def _answer_and_explanation(text):
    obj = L._load(text.strip())
    if obj is None:
        return text.strip(), ""
    prose = obj.get("explanation")
    answer = {k: v for k, v in obj.items() if k != "explanation"}
    return json.dumps(answer, ensure_ascii=False, sort_keys=True), prose if isinstance(prose, str) else ""


def judge_prompt(task, text):
    """Render the pinned judge prompt for one response. Offline: it is never sent from here."""
    spec()
    w = L.world(task)
    if w.task.base not in L.EXPLAINED:
        raise ValueError("the judge only reviews explained families")
    rubric = L.rubric()
    answer, prose = _answer_and_explanation(text)
    records = "\n".join(block.strip() for _, _, block in w.records)
    items = "\n".join(f"{h['id']} {h['name']} (scale {h['scale']}): {h['text']}" for h in rubric["human"])
    return PROMPT_PATH.read_text(encoding="utf-8").format(
        records=records, question=w.question, oracle=json.dumps(w.expected, ensure_ascii=False, sort_keys=True),
        answer=answer, explanation=prose, rubric=L.RUBRIC_ID, items=items)


def judge_problems(config, evaluated=()):
    """Reasons a judge configuration may not run. ``evaluated``: dicts with model_id and model_family."""
    s, problems = spec(), []
    for key in s["judge"]["required"]:
        if config.get(key) in (None, ""):
            problems.append(f"missing {key}")
    expected = dict(prompt_sha256=s["judge"]["prompt_sha256"], rubric=L.RUBRIC_ID, rubric_sha256=L.RUBRIC_SHA256,
                    temperature=s["judge"]["temperature"], review=SPEC_ID)
    problems += [f"{k} must be {v!r}" for k, v in expected.items() if k in config and config[k] != v]
    for model in evaluated:
        for key in ("model_id", "model_family"):
            mine, theirs = str(config.get(key, "")).casefold(), str(model.get(key, "")).casefold()
            if mine and mine == theirs:
                problems.append(f"judge {key} equals an evaluated model")
    return sorted(set(problems))


def _band(total, ambiguous, s):
    if total is None:
        return "none"
    if ambiguous:
        return "mid"
    return next(name for name in ("low", "mid", "high") if s["bands"][name][0] <= total <= s["bands"][name][1])


def judge_record(response_id, raw, config, evaluated=()):
    """Parse one judge reply into a provisional record. Invalid replies keep band ``none``."""
    s = spec()
    problems = judge_problems(config, evaluated)
    if problems:
        raise ValueError("judge configuration: " + "; ".join(problems))
    scales = {h["id"]: h["scale"] for h in L.rubric()["human"]}
    obj = L._load(raw.strip()) if isinstance(raw, str) else None
    scores = error = None
    ambiguous = False
    if obj is None:
        error = "unparseable"
    elif any(type(obj.get(k)) is not int or obj[k] not in scale for k, scale in scales.items()):
        error = "out_of_scale"
    elif type(obj.get("ambiguous", False)) is not bool:
        error = "ambiguous_not_boolean"
    else:
        scores = {k: obj[k] for k in scales}
        ambiguous = obj.get("ambiguous", False)
    total = sum(scores.values()) if scores else None
    return dict(status="provisional", definitive=False, review=SPEC_ID, response_id=response_id,
                judge={k: config[k] for k in s["judge"]["required"]}, scores=scores, total=total,
                ambiguous=ambiguous, band=_band(total, ambiguous, s), error=error,
                rationale=obj.get("rationale") if isinstance(obj, dict) and scores else None)


def attach(assessment, record):
    """Return a copy of an assess() result with a provisional judge record. Nothing else changes."""
    out = copy.deepcopy(assessment)
    if out.get("explanation") is None:
        raise ValueError("no explanation to attach a judge record to")
    if record["status"] != "provisional" or record["definitive"]:
        raise ValueError("judge records are provisional")
    out["explanation"]["judge"] = record
    out["explanation"]["quality"] = "provisional: judge only, pending blinded human review"
    return out


# --- stratified sample ------------------------------------------------------------------------------

def _discrepant(item):
    auto = item["assessment"]["explanation"]["auto"]
    band = item["band"]
    return (band == "high" and auto == 0) or (band == "low" and auto >= 5 / 6)


def strata(items):
    """Group items by (family, outcome, band). Each item needs response_id, task, assessment
    and judge (a judge_record or None)."""
    groups = defaultdict(list)
    for item in items:
        judge = item.get("judge")
        row = dict(item, band=judge["band"] if judge else "none",
                   outcome="correct" if item["assessment"]["correct"] else "incorrect")
        groups[(item["task"]["family"], row["outcome"], row["band"])].append(row)
    return dict(groups)


def _allocate(sizes, floors, target):
    quota = dict(floors)
    rest = max(0, target - sum(quota.values()))
    room = {k: sizes[k] - quota[k] for k in sizes}
    total_room = sum(room.values())
    if not rest or not total_room:
        return quota
    shares = {k: Fraction(rest * room[k], total_room) for k in sizes}
    for k in sizes:
        quota[k] += min(room[k], math.floor(shares[k]))
    left = min(rest, total_room) - sum(quota[k] - floors[k] for k in sizes)
    for k in sorted(sizes, key=lambda k: (-(shares[k] - math.floor(shares[k])), k)):
        if left <= 0:
            break
        if quota[k] < sizes[k]:
            quota[k] += 1
            left -= 1
    return quota


def sample(items):
    """Deterministic stratified sample for blinded human review, independent of input order."""
    s = spec()
    cfg = s["sampling"]
    groups = strata(items)
    ordered, floors = {}, {}
    for key, rows in groups.items():
        rows = sorted(rows, key=lambda r: r["response_id"])
        random.Random(f"{cfg['seed']}/{'|'.join(key)}").shuffle(rows)
        rows.sort(key=lambda r: not _discrepant(r))         # stable: discrepant first, shuffled order kept
        ordered[key] = rows
        floors[key] = max(min(len(rows), cfg["min_per_stratum"]),
                          min(sum(map(_discrepant, rows)), cfg["max_discrepant_per_stratum"]))
    quota = _allocate({k: len(v) for k, v in ordered.items()}, floors, cfg["target_items"])
    frac = s["raters"]["overlap_fraction"]
    chosen = []
    for key in sorted(ordered):
        n = quota[key]
        overlap = max(1, math.ceil(frac * n)) if n else 0
        for i, row in enumerate(ordered[key][:n]):
            chosen.append(dict(row, stratum=list(key), overlap=i < overlap, discrepant=_discrepant(row)))
    return dict(review=SPEC_ID, items=chosen,
                strata={"|".join(k): dict(size=len(ordered[k]), sampled=quota[k]) for k in sorted(ordered)})


def packets(selection, raters=None):
    """Blind the sample and split it between raters. Returns (packets, key); the key stays private."""
    s = spec()
    raters = raters or s["raters"]["count"]
    if raters < 2:
        raise ValueError("at least two raters are required")
    seed = s["sampling"]["seed"]
    rows = sorted(selection["items"], key=lambda r: r["response_id"])
    random.Random(f"{seed}/blind").shuffle(rows)
    key, out, turn = {}, defaultdict(list), 0
    for i, row in enumerate(rows):
        blind = f"B{i + 1:04d}"
        key[blind] = row["response_id"]
        task = L.Task(**row["task"])
        w = L.world(task)
        answer, prose = _answer_and_explanation(row["text"])
        shown = dict(blind_id=blind, family=task.family, lang=task.lang,
                     records=[block.strip() for _, _, block in w.records], question=w.question,
                     oracle=w.expected, answer=answer, explanation=prose)
        if row["overlap"]:
            targets = range(raters)
        else:
            targets, turn = [turn % raters], turn + 1
        for r in targets:
            out[r].append(shown)
    for r in out:
        random.Random(f"{seed}/rater/{r}").shuffle(out[r])
    return {f"rater-{r + 1}": out[r] for r in sorted(out)}, key


# --- agreement --------------------------------------------------------------------------------------

def _weight(a, b, categories, weights):
    if weights is None:
        return float(a != b)
    d = abs(categories.index(a) - categories.index(b)) / (len(categories) - 1)
    return d if weights == "linear" else d * d


def cohen_kappa(a, b, categories=None, weights=None):
    """Cohen's kappa for two raters; ``weights`` None, "linear" or "quadratic"."""
    if len(a) != len(b) or not a:
        raise ValueError("paired, non-empty ratings required")
    categories = list(categories or sorted(set(a) | set(b)))
    n = len(a)
    pa, pb = Counter(a), Counter(b)
    observed = sum(_weight(x, y, categories, weights) for x, y in zip(a, b)) / n
    expected = sum(pa[x] * pb[y] * _weight(x, y, categories, weights) for x in categories for y in categories) / n / n
    return 1.0 if expected == 0 else 1 - observed / expected


def fleiss_kappa(ratings, categories=None):
    """Fleiss' kappa. ``ratings``: one list per item, every item rated by the same number of raters."""
    categories = list(categories or sorted({r for item in ratings for r in item}))
    m = {len(item) for item in ratings}
    if len(m) != 1 or m == {0} or m == {1}:
        raise ValueError("every item needs the same number (at least two) of ratings")
    m, n = m.pop(), len(ratings)
    counts = [Counter(item) for item in ratings]
    p = [sum(c[k] for c in counts) / (n * m) for k in categories]
    per_item = [(sum(v * v for v in c.values()) - m) / (m * (m - 1)) for c in counts]
    pbar, pe = sum(per_item) / n, sum(x * x for x in p)
    return 1.0 if pe == 1 else (pbar - pe) / (1 - pe)


def krippendorff_alpha(units, metric="nominal", categories=None):
    """Krippendorff's alpha. ``units``: one list of ratings per item; None marks a missing rating.
    ``metric``: nominal, ordinal or interval."""
    units = [[v for v in u if v is not None] for u in units]
    units = [u for u in units if len(u) >= 2]
    values = sorted({v for u in units for v in u}) if categories is None else list(categories)
    if not units:
        raise ValueError("no unit has two ratings")
    o = defaultdict(float)
    for u in units:
        for i, a in enumerate(u):
            for j, b in enumerate(u):
                if i != j:
                    o[a, b] += 1 / (len(u) - 1)
    nc = Counter()
    for (a, _), v in o.items():
        nc[a] += v
    n = sum(nc.values())

    def delta(a, b):
        if metric == "nominal":
            return float(a != b)
        if metric == "interval":
            return float(a - b) ** 2
        if metric == "ordinal":
            lo, hi = sorted((values.index(a), values.index(b)))
            return (sum(nc[values[g]] for g in range(lo, hi + 1)) - (nc[a] + nc[b]) / 2) ** 2
        raise ValueError(metric)

    do = sum(v * delta(a, b) for (a, b), v in o.items())
    de = sum(nc[a] * nc[b] * delta(a, b) for a in values for b in values) / (n - 1)
    return 1.0 if de == 0 else 1 - do / de


def reliability(alpha):
    t = spec()["agreement"]["thresholds"]
    return "reliable" if alpha >= t["reliable"] else "tentative" if alpha >= t["tentative"] else "unreliable"


# --- effort -----------------------------------------------------------------------------------------

def effort(items, overlap, raters=None, minutes=None):
    """Hours per rater: overlap items, an even share of the rest, and the calibration items."""
    s = spec()
    raters = raters or s["raters"]["count"]
    minutes = s["effort"]["minutes_per_item"] if minutes is None else minutes
    per_rater = overlap + (items - overlap) / raters + s["raters"]["calibration_items"]
    return dict(items=items, overlap=overlap, raters=raters, items_per_rater=round(per_rater, 1),
                minutes_per_item=minutes, hours_per_rater=round(per_rater * minutes / 60, 2),
                hours_total=round(raters * per_rater * minutes / 60, 2))


def planning_effort():
    """Pre-campaign estimate for one configuration, before any stratum size is known.

    nominal: target_items spread over few strata (overlap about overlap_fraction of the items).
    upper: every possible stratum is non-empty, so each takes min_per_stratum items and at least
    one overlap item, capped by the explanations available."""
    s = spec()
    cfg, frac = s["sampling"], s["raters"]["overlap_fraction"]
    nominal_items = cfg["target_items"]
    nominal_overlap = math.ceil(frac * nominal_items)
    per = cfg["min_per_stratum"]
    upper_items = min(s["effort"]["explanations_per_configuration"],
                      max(nominal_items, s["effort"]["possible_strata"] * per))
    upper_overlap = s["effort"]["possible_strata"] * max(1, math.ceil(frac * per))
    out = {}
    for name, (n, ov) in dict(nominal=(nominal_items, nominal_overlap), upper=(upper_items, upper_overlap)).items():
        out[name] = dict(expected=effort(n, ov), pessimistic=effort(n, ov, minutes=s["effort"]["pessimistic_minutes_per_item"]))
    return out


def explained_waves(plan):
    """Explained responses per configuration in a frozen plan file."""
    waves = json.loads(Path(plan).read_text(encoding="utf-8"))
    return Counter(w["family"] for w in waves if re.split("_", w["family"])[0] in L.EXPLAINED)
