"""Controlled quantization, reasoning and inference configuration matrix (protocol M10).

A matrix manifest names configurations of one model, their factor levels
(quantization, KV cache, MTP or draft decoding, reasoning) and their full run
metadata: weights, engine revision, backend, context, hardware, driver,
budget and suite. Comparisons are declared up front:

``matched``  the two configurations differ only in the metadata that the varied
             factor is allowed to change, and every held field is known and
             equal. Only these comparisons support statements about the factor.
``native``   each configuration runs at its own defaults. Reported descriptively,
             never as the effect of a factor.

Repeats run in counterbalanced blocks (ABBA order, optionally shuffled with a
seed), because switching quantization or MTP needs a server restart. Fixed
wall-clock runs and controlled token/request-budget runs are separate budget
modes and are never compared with each other. Thermal pauses and incidents are
recorded per block and never used to drop outcomes after the fact.
"""

import argparse
import json
import math
import platform
import random
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

from .cases import canonical
from .suites import digest

VERSION = 1
BUDGETS = ("controlled", "wall_clock")
ORDERS = ("abba", "shuffled")
# Metadata every configuration must state. "unknown" is allowed only for historical runs.
REQUIRED = (
    "model.name", "model.weights_sha256", "model.quantization", "model.kv_cache",
    "engine.name", "engine.revision", "engine.backend",
    "decoding.draft", "decoding.reasoning", "decoding.temperature", "decoding.max_tokens",
    "context.declared", "hardware.accelerator", "hardware.driver", "hardware.power_limit_w",
    "budget.mode", "suite.name", "suite.version", "suite.digest",
)
# Metadata a factor may change. Everything else must match in a matched comparison.
FACTOR_PATHS = {
    "quantization": {"model.quantization", "model.weights_sha256", "model.weights"},
    "kv_cache": {"model.kv_cache"},
    "mtp": {"decoding.draft", "decoding.draft_tokens", "decoding.draft_weights_sha256"},
    "reasoning": {"decoding.reasoning"},
    "effort": {"decoding.reasoning"},
}
# Where each factor's level is stated in the metadata. ``mtp`` only fixes whether drafting is on.
FACTOR_META = {"quantization": "model.quantization", "kv_cache": "model.kv_cache", "reasoning": "decoding.reasoning",
               "effort": "decoding.reasoning", "mtp": "decoding.draft"}
# Launch flags each factor may change in ``engine.command``. Every other flag must be identical.
FACTOR_FLAGS = {
    "quantization": {"-m", "--model"},
    "kv_cache": {"-ctk", "-ctv", "--cache-type-k", "--cache-type-v"},
    "mtp": {"-md", "--model-draft", "--draft", "--draft-max", "--draft-min", "--spec-type", "--mtp", "--n-draft"},
    "reasoning": {"-rea", "--reasoning", "--reasoning-budget", "--reasoning-effort"},
    "effort": {"-rea", "--reasoning", "--reasoning-budget", "--reasoning-effort"},
}
# Free-form records that are never configuration: they take no part in matching.
OBSERVED = {"hardware.thermal", "notes"}
UNKNOWN = "unknown"


def flatten(value, prefix=""):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            out.update(flatten(item, f"{prefix}{key}."))
        return out
    return {prefix[:-1]: value}


def config_map(manifest):
    return {c["id"]: c for c in manifest["configurations"]}


def _command(value, flags):
    """A launch command without the flags (and their values) that the varied factors control."""
    if not isinstance(value, list):
        return value
    out, skip = [], False
    for token in value:
        if skip:
            skip = False
            continue
        if token in flags:
            skip = True
            continue
        out.append(token)
    return out


def factor_consistent(config, factor):
    level = config.get("factors", {}).get(factor)
    stated = flatten(config.get("metadata", {})).get(FACTOR_META.get(factor))
    if factor not in FACTOR_META or stated is None:
        return True
    if factor == "mtp":
        return (level == "off") == (stated == "off")
    return level == stated


def check_pair(manifest, comparison, a, b):
    """Problems that make (a, b) unfit for this comparison. Empty means compatible."""
    configs = config_map(manifest)
    problems = []
    if a not in configs or b not in configs:
        return [f"{comparison['id']}: unknown configuration {a if a not in configs else b}"]
    first, second = configs[a], configs[b]
    vary = set(comparison["vary"])
    fa, fb = first.get("factors", {}), second.get("factors", {})
    changed = {k for k in fa.keys() | fb.keys() if fa.get(k) != fb.get(k)}
    if not changed:
        problems.append(f"{comparison['id']}: {a} and {b} have identical factors")
    if comparison["kind"] == "native":
        return problems
    if changed != vary:
        problems.append(f"{comparison['id']}: {a} vs {b} change factors {sorted(changed)}, declared {sorted(vary)}")
    allowed = set().union(*(FACTOR_PATHS.get(f, set()) for f in vary)) | OBSERVED
    ma, mb = flatten(first["metadata"]), flatten(second["metadata"])
    flags = set().union(*(FACTOR_FLAGS.get(f, set()) for f in vary))
    for meta in (ma, mb):
        if "engine.command" in meta:
            meta["engine.command"] = _command(meta["engine.command"], flags)
    for path in sorted((ma.keys() | mb.keys()) - allowed):
        va, vb = ma.get(path), mb.get(path)
        if UNKNOWN in (va, vb) or (path not in ma or path not in mb):
            # Absent or unknown on either side cannot be shown to match. ``null`` on both sides means not applicable.
            problems.append(f"{comparison['id']}: {path} is not known for both {a} and {b}")
        elif canonical(va) != canonical(vb):
            problems.append(f"{comparison['id']}: {path} differs ({va!r} vs {vb!r}) but only {sorted(vary)} may vary")
    if first.get("provenance") == "historical" or second.get("provenance") == "historical":
        problems.append(f"{comparison['id']}: historical runs cannot enter a matched comparison")
    return problems


def pending(manifest):
    """Metadata still to be filled in on the target machine, written as ``"pending: <how>"``.

    Blocked configurations are never run, so their placeholders are not pending work.
    """
    return [f"{c.get('id')}: {path} {value}" for c in manifest.get("configurations", [])
            if c.get("status") != "blocked"
            for path, value in flatten(c.get("metadata", {})).items()
            if isinstance(value, str) and value.startswith("pending:")]


def validate(manifest, allow_pending=False):
    """Every problem in the manifest. A manifest with problems must not be run or analysed.

    ``allow_pending`` accepts a prepared manifest whose machine-specific values are still marked pending.
    """
    problems = [] if allow_pending else pending(manifest)
    if manifest.get("version") != VERSION:
        return [f"unsupported manifest version {manifest.get('version')!r}"]
    configs = manifest.get("configurations", [])
    ids = [c.get("id") for c in configs]
    if len(set(ids)) != len(ids) or None in ids:
        problems.append("configuration ids must be present and unique")
    factors = manifest.get("factors", {})
    if not any(c.get("status") != "blocked" for c in configs):
        problems.append("no runnable configuration")
    for config in configs:
        meta = flatten(config.get("metadata", {}))
        missing_levels = factors.keys() - config.get("factors", {}).keys()
        if missing_levels:
            problems.append(f"{config.get('id')}: no level for factors {sorted(missing_levels)}")
        for name in factors.keys() & config.get("factors", {}).keys():
            if not factor_consistent(config, name):
                problems.append(f"{config.get('id')}: factor {name} disagrees with {FACTOR_META[name]}")
        if config.get("status") == "blocked":
            continue
        if config.get("provenance") != "historical" and isinstance(meta.get("suite.digest"), str) \
                and not meta["suite.digest"].startswith("pending:"):
            try:
                if meta["suite.digest"] != suite_digest(meta.get("suite.name")):
                    problems.append(f"{config.get('id')}: suite.digest does not match the installed "
                                    f"{meta.get('suite.name')} suite")
            except (ImportError, AttributeError, ValueError):
                problems.append(f"{config.get('id')}: unknown suite {meta.get('suite.name')!r}")
        for path in REQUIRED:
            if path not in meta:
                problems.append(f"{config.get('id')}: missing metadata {path}")
            elif meta[path] == UNKNOWN and config.get("provenance") != "historical":
                problems.append(f"{config.get('id')}: {path} is unknown")
        for name, level in config.get("factors", {}).items():
            if level not in factors.get(name, []):
                problems.append(f"{config.get('id')}: factor {name}={level!r} is not a declared level")
        if meta.get("budget.mode") not in BUDGETS:
            problems.append(f"{config.get('id')}: budget.mode must be one of {BUDGETS}")
    design = manifest.get("design", {})
    if not isinstance(design.get("repeats"), int) or design["repeats"] < 1:
        problems.append("design.repeats must be a positive integer")
    if design.get("order") not in ORDERS or not isinstance(design.get("seed"), int):
        problems.append(f"design.order must be one of {ORDERS} with an integer seed")
    by_id = config_map(manifest) if not problems else {c.get("id"): c for c in configs}
    for comparison in manifest.get("comparisons", []):
        if comparison.get("kind") not in ("matched", "native"):
            problems.append(f"{comparison.get('id')}: kind must be matched or native")
            continue
        if not set(comparison.get("vary", [])) <= factors.keys():
            problems.append(f"{comparison['id']}: varies an undeclared factor")
            continue
        pairs = comparison.get("pairs", [])
        if not pairs or any(not isinstance(p, list) or len(p) != 2 or p[0] == p[1] for p in pairs):
            problems.append(f"{comparison['id']}: needs at least one pair of two distinct configurations")
            continue
        if comparison.get("status") == "blocked":
            continue
        for a, b in pairs:
            problems += check_pair(manifest, comparison, a, b)
        # One comparison, one budget mode: wall-clock and controlled results are never mixed.
        modes = {flatten(by_id[x]["metadata"]).get("budget.mode") for pair in pairs for x in pair if x in by_id}
        if len(modes) > 1:
            problems.append(f"{comparison['id']}: mixes wall-clock and controlled budgets")
    blocked = [c for c in configs if c.get("status") == "blocked"]
    for comparison in manifest.get("comparisons", []):
        for pair in comparison.get("pairs", []):
            if any(x in {c["id"] for c in blocked} for x in pair) and comparison.get("status") != "blocked":
                problems.append(f"{comparison['id']}: uses a blocked configuration but is not marked blocked")
    return problems


def plan(manifest):
    """Counterbalanced block schedule: every configuration once per repeat."""
    design = manifest["design"]
    runnable = [c["id"] for c in manifest["configurations"] if c.get("status") != "blocked"]
    rng = random.Random(design["seed"])
    blocks = []
    for repeat in range(design["repeats"]):
        if design["order"] == "shuffled":
            order = rng.sample(runnable, len(runnable))
        else:
            shift = (repeat // 2) % len(runnable)
            rotated = runnable[shift:] + runnable[:shift]
            order = rotated if repeat % 2 == 0 else rotated[::-1]
        for position, config in enumerate(order):
            blocks.append({"repeat": repeat, "position": position, "config": config})
    return blocks


def plan_sha256(manifest):
    return digest([VERSION, manifest, plan(manifest)])


# Outcomes per suite. ``None`` means the attempt is not scored (unsupported or infrastructure).

def outcome(suite, row):
    if suite == "contracts":
        key = (row["fixture"], row["mode"] + ("" if row.get("forced", True) else "-unforced"))
        return key, None if row["outcome"] in ("unsupported", "infrastructure") else row["outcome"] == "pass"
    if suite == "recovery":
        key = (row["scenario"], row["policy"])
        return key, None if row["outcome"] == "infrastructure" else row["outcome"] in ("first_pass", "recovered")
    if suite == "longctx":
        key = (row["fixture"], row["lang"], row["target"], str(row["depth"]))
        return key, None if row["category"] in ("unsupported", "infrastructure") else row["category"] == "pass"
    if suite == "matrix":
        # Effort is a configuration in this protocol, so the case alone identifies the outcome.
        return (row["case"],), row.get("passed")
    raise ValueError(f"unsupported suite {suite!r}")


def suite_digest(name):
    """Digest of a suite's fixed fixtures, as recorded in run metadata."""
    if name == "matrix":
        from dataclasses import asdict
        from .matrix import PROJECTS
        return digest({n: asdict(c) for n, c in PROJECTS.items()})
    module = __import__(f"benchmancer.{name}", fromlist=["SUITE_SHA256"])
    return getattr(module, "SUITE_SHA256", None) or module.suite_digest()


def load_blocks(index, root, manifest=None):
    """Outcomes keyed by (config, repeat, case) from a run index written while executing the plan."""
    outcomes, incidents = {}, defaultdict(list)
    configs = config_map(manifest) if manifest else {}
    if manifest:
        planned = {(b["config"], b["repeat"]) for b in plan(manifest)}
        seen = [(b["config"], b["repeat"]) for b in index["blocks"]]
        if len(seen) != len(set(seen)) or not set(seen) <= planned:
            raise ValueError("the run index has duplicate or unplanned blocks")
        names = {flatten(c["metadata"]).get("suite.name") for c in configs.values() if c.get("status") != "blocked"}
        if names != {index["suite"]}:
            raise ValueError(f"the run index is for suite {index['suite']!r}, the manifest for {sorted(names)}")
    for block in index["blocks"]:
        rows = [json.loads(line) for line in (Path(root) / block["path"]).read_text().splitlines() if line.strip()]
        meta = flatten(configs[block["config"]]["metadata"]) if configs else {}
        declared = meta.get("suite.digest")
        for row in rows:
            if declared and index["suite"] != "matrix" and row.get("suite_sha256") != declared:
                raise ValueError(f"{block['path']}: suite digest missing or different from the manifest")
            if index["suite"] == "matrix" and meta and row["settings"]["reasoning_effort"] != meta["decoding.reasoning"]:
                raise ValueError(f"{block['path']}: effort differs from the configuration")
            key, passed = outcome(index["suite"], row)
            slot = (block["config"], block["repeat"], key)
            if slot in outcomes:
                raise ValueError(f"duplicate outcome for {slot}")
            outcomes[slot] = passed
        incidents[block["config"]] += block.get("incidents", [])
        temperature = [t for t in (block.get("temperature_c") or {}).values() if isinstance(t, (int, float))]
        if temperature:
            incidents[block["config"]].append({"type": "temperature", "max_c": max(temperature)})
    return outcomes, incidents


def wilson(passed, n, z=1.96):
    if not n:
        return None
    p = passed / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar(b, c):
    """Two-sided exact McNemar p-value on discordant pairs."""
    n = b + c
    if not n:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def paired(outcomes, a, b, repeats, seed=0, resamples=2000):
    """Paired outcomes of b against a, cluster-bootstrapped by case (repeats of one case stay together)."""
    cases = sorted({k for (c, _, k) in outcomes if c in (a, b)}, key=canonical)
    table = Counter()
    by_case = defaultdict(list)
    votes = defaultdict(lambda: [0, 0, 0])  # per case: passes of a, passes of b, scored repeats
    missing = 0
    for case in cases:
        for repeat in range(repeats):
            x, y = outcomes.get((a, repeat, case)), outcomes.get((b, repeat, case))
            if x is None or y is None:
                missing += 1
                continue
            table[x, y] += 1
            by_case[case].append(int(y) - int(x))
            votes[case][0] += x
            votes[case][1] += y
            votes[case][2] += 1
    # Repeats of one case are not independent: the exact test runs on cases, each decided by the majority of
    # its repeats. A tie within a case counts as no preference.
    discordant = Counter()
    for pa, pb, n_case in votes.values():
        wa, wb = 2 * pa > n_case, 2 * pb > n_case
        ta, tb = 2 * pa == n_case, 2 * pb == n_case
        if not (ta or tb) and wa != wb:
            discordant["a" if wa else "b"] += 1
    n = sum(table.values())
    result = {"pairs": n, "missing": missing, "both_pass": table[True, True], "only_a": table[True, False],
              "only_b": table[False, True], "both_fail": table[False, False],
              "rate_a": (table[True, True] + table[True, False]) / n if n else None,
              "rate_b": (table[True, True] + table[False, True]) / n if n else None}
    result["difference"] = (result["rate_b"] - result["rate_a"]) if n else None
    result["cases"] = len(votes)
    result["case_only_a"], result["case_only_b"] = discordant["a"], discordant["b"]
    result["mcnemar_p"] = mcnemar(discordant["a"], discordant["b"])
    clusters = list(by_case.values())
    if len(clusters) >= 2:
        rng = random.Random(seed)
        draws = []
        for _ in range(resamples):
            sample = [rng.choice(clusters) for _ in clusters]
            total = sum(len(s) for s in sample)
            draws.append(sum(sum(s) for s in sample) / total)
        draws.sort()
        result["ci95"] = (draws[int(0.025 * resamples)], draws[int(0.975 * resamples) - 1])
    else:
        result["ci95"] = None
    result["wilson_a"] = wilson(result["only_a"] + result["both_pass"], n)
    result["wilson_b"] = wilson(result["only_b"] + result["both_pass"], n)
    return result


def _pct(value):
    return "—" if value is None else f"{value:.0%}"


def _interval(pair):
    return "—" if not pair else f"[{pair[0]:+.0%}, {pair[1]:+.0%}]"


def analyze(manifest, index, root):
    problems = validate(manifest)
    if problems:
        raise ValueError("invalid manifest: " + "; ".join(problems))
    if index.get("plan_sha256") != plan_sha256(manifest):
        raise ValueError("the run index was produced from a different manifest or plan")
    outcomes, incidents = load_blocks(index, root, manifest)
    planned = plan(manifest)
    done = {(b["config"], b["repeat"]) for b in index["blocks"]}
    configs = config_map(manifest)
    repeats = manifest["design"]["repeats"]
    out = [f"# Matriz de configuraciones · {manifest['name']}", "",
           f"Plan `{index['plan_sha256'][:12]}` · {repeats} repeticiones · orden {manifest['design']['order']} · "
           f"semilla {manifest['design']['seed']} · bloques ejecutados {len(done)}/{len(planned)}", ""]
    modes = defaultdict(list)
    for comparison in manifest["comparisons"]:
        if comparison.get("status") == "blocked":
            continue
        modes[flatten(configs[comparison["pairs"][0][0]]["metadata"])["budget.mode"]].append(comparison)
    titles = {"controlled": "Presupuesto controlado de tokens y peticiones (comparación de capacidad)",
              "wall_clock": "Reloj fijo de extremo a extremo (utilidad práctica)"}
    for mode in BUDGETS:
        if not modes.get(mode):
            continue
        out += [f"## {titles[mode]}", "",
                "| Comparación | Tipo | A → B | Pares | Ambas bien | Solo A | Solo B | Ambas mal | Tasa A | Tasa B | "
                "Diferencia B − A [IC 95 %] | Casos discordantes A/B | McNemar p (casos) | Sin puntuar |",
                "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|"]
        notes = []
        for comparison in modes[mode]:
            for a, b in comparison["pairs"]:
                r = paired(outcomes, a, b, repeats, seed=manifest["design"]["seed"])
                out.append(f"| {comparison['id']} | {comparison['kind']} | {a} → {b} | {r['pairs']} | "
                           f"{r['both_pass']} | {r['only_a']} | {r['only_b']} | {r['both_fail']} | "
                           f"{_pct(r['rate_a'])} | {_pct(r['rate_b'])} | "
                           f"{'—' if r['difference'] is None else format(r['difference'], '+.0%')} "
                           f"{_interval(r['ci95'])} | {r['case_only_a']}/{r['case_only_b']} | {r['mcnemar_p']:.3f} | "
                           f"{r['missing']} |")
                if r["case_only_a"] + r["case_only_b"] < 6:
                    notes.append(f"{comparison['id']} ({a} → {b}): solo {r['case_only_a'] + r['case_only_b']} casos "
                                 "discordantes; la prueba tiene muy poca potencia.")
            if comparison["kind"] == "native":
                notes.append(f"{comparison['id']}: comparación nativa, cada configuración con sus valores por defecto. "
                             "Describe diferencias, no el efecto de un factor.")
            else:
                notes.append(f"{comparison['id']}: emparejada; solo varía {', '.join(comparison['vary'])}. El resto de "
                             "metadatos es conocido e idéntico.")
        out += [""] + [f"- {n}" for n in notes] + [""]
    out += ["## Incidencias", "", "Las incidencias se registran por bloque y no excluyen resultados.", "",
            "| Configuración | Incidencias | Pausas térmicas (s) | Temperatura máx. (°C) |", "|---|---:|---:|---:|"]
    for config in configs:
        events = incidents.get(config, [])
        pauses = sum(e.get("seconds", 0) for e in events if e.get("type") == "thermal_pause")
        hottest = max((e["max_c"] for e in events if e.get("type") == "temperature"), default=None)
        count = sum(e.get("type") != "temperature" for e in events)
        out.append(f"| {config} | {count} | {pauses:g} | {'—' if hottest is None else format(hottest, 'g')} |")
    blocked = [c["id"] for c in manifest["configurations"] if c.get("status") == "blocked"]
    if blocked:
        out += ["", "Configuraciones bloqueadas (pesos o hardware no disponibles): " + ", ".join(blocked) + "."]
    return "\n".join(out) + "\n"


# Historical runs.

def historical(run_dir):
    """Read a published matrix export as an unmatched configuration. Unknown metadata stays unknown."""
    run_dir = Path(run_dir)
    protocol = json.loads((run_dir / "protocol.json").read_text())
    label = protocol["label"]
    tokens = label.split()
    quant = re.search(r"(?<![\w-])((?:DMix-)?I?Q\d\w*|BF16|F16)(?![\w-])", label, re.IGNORECASE)
    quant = quant[1] if quant else UNKNOWN
    if re.search(r"\bMTP[\s_-]*off\b", label, re.IGNORECASE):
        draft = "off"
    elif re.search(r"\bMTP[\s_-]*\d+\b", label, re.IGNORECASE):
        draft = "mtp"
    else:
        draft = UNKNOWN
    revision = tokens[0] if tokens and re.fullmatch(r"[0-9a-f]{7,40}", tokens[0]) else UNKNOWN
    meta = {
        "model": {"name": protocol["model"], "weights_sha256": UNKNOWN, "quantization": quant, "kv_cache": UNKNOWN},
        "engine": {"name": UNKNOWN, "revision": revision, "backend": UNKNOWN},
        "decoding": {"draft": draft, "reasoning": "low+high", "temperature": 0,
                     "max_tokens": protocol["settings"][0]["max_tokens"]},
        "context": {"declared": UNKNOWN}, "hardware": {"accelerator": UNKNOWN, "driver": UNKNOWN,
                                                       "power_limit_w": UNKNOWN},
        "budget": {"mode": "wall_clock", "limits": {"timeout_s": protocol["timeout"],
                                                     "max_requests": protocol["max_requests"]}},
        "suite": {"name": "matrix", "version": protocol["version"], "digest": UNKNOWN},
    }
    rows = [json.loads(line) for line in (run_dir / "scores.jsonl").read_text().splitlines() if line.strip()]
    return {"id": run_dir.name, "provenance": "historical", "matched": False, "metadata": meta,
            "unknown": sorted(k for k, v in flatten(meta).items() if v == UNKNOWN), "attempts": len(rows),
            "passed": sum(bool(r["passed"]) for r in rows)}


def historical_report(run_dirs):
    out = ["# Ejecuciones históricas (no emparejadas)", "",
           "Estas ejecuciones se publicaron antes del protocolo M10. Se leen tal cual y se marcan como no emparejadas: "
           "no registran pesos, backend, controlador ni contexto real, y difieren en modelo, cuantización, MTP y "
           "pausas térmicas. No admiten conclusiones causales sobre ningún factor.", "",
           "| Ejecución | Modelo | Cuantización | Borrador | Aciertos | Campos desconocidos |", "|---|---|---|---|---:|---:|"]
    for path in run_dirs:
        h = historical(path)
        meta = h["metadata"]
        out.append(f"| {h['id']} | {meta['model']['name']} | {meta['model']['quantization']} | "
                   f"{meta['decoding']['draft']} | {h['passed']}/{h['attempts']} | {len(h['unknown'])} |")
    return "\n".join(out) + "\n"


def collect(url, timeout=10):
    """Observed metadata from a llama.cpp-compatible server and this host. The operator supplies the rest."""
    observed = {"host": {"system": platform.system(), "machine": platform.machine(),
                         "python": platform.python_version()}}
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/props", timeout=timeout) as reply:
            props = json.load(reply)
        observed["context.actual"] = props.get("default_generation_settings", {}).get("n_ctx")
        observed["model_path"] = props.get("model_path")
        observed["build_info"] = props.get("build_info")
    except (OSError, ValueError):
        observed["props"] = "unavailable"
    return observed


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m benchmancer.configs", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "plan"):
        cmd = sub.add_parser(name)
        cmd.add_argument("manifest")
        cmd.add_argument("--allow-pending", action="store_true", help="Accept values marked pending")
    ana = sub.add_parser("analyze")
    ana.add_argument("manifest")
    ana.add_argument("index", help="Run index JSON written while executing the plan")
    his = sub.add_parser("historical")
    his.add_argument("runs", nargs="+")
    col = sub.add_parser("collect")
    col.add_argument("--url", required=True)
    args = parser.parse_args(argv)
    if args.command == "historical":
        sys.stdout.write(historical_report(args.runs))
        return 0
    if args.command == "collect":
        print(json.dumps(collect(args.url), indent=2, sort_keys=True))
        return 0
    manifest = json.loads(Path(args.manifest).read_text())
    problems = validate(manifest, getattr(args, "allow_pending", False))
    if args.command == "validate":
        waiting = pending(manifest)
        print("\n".join(problems) or f"OK · plan {plan_sha256(manifest)}" +
              (f" · {len(waiting)} pending values to fill in" if waiting else ""))
        return 1 if problems else 0
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    if args.command == "plan":
        print(json.dumps({"plan_sha256": plan_sha256(manifest), "blocks": plan(manifest)}, indent=2))
        return 0
    index_path = Path(args.index)
    sys.stdout.write(analyze(manifest, json.loads(index_path.read_text()), index_path.parent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
