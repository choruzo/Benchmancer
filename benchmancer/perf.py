"""Code efficiency and resource regression benchmarks (protocol M08, opt-in).

A patch can pass every functional test and still allocate or compute far more
than needed, as the BarrelList pilot showed. Each case here has a reference
implementation, a functionally equivalent but wasteful control, a functional
gate and size-scaled workloads. Measurements run one subprocess per
implementation and size, under resource limits:

- wall time: warm-ups, then ``repeats`` timed calls with the collector off;
- Python allocation peak: ``tracemalloc`` in separate calls, never mixed with timing;
- process RSS: ``ru_maxrss`` of the measuring process, which includes the interpreter.

Comparisons are ratios to the reference measured on the same host in the same
invocation, with a noise band from A/A repeats. Timing never asserts a
complexity class. Functional eligibility, time, allocation, RSS and growth stay
separate columns. There is no composite score.
"""

import argparse
import hashlib
import json
import os
import platform
import resource
import secrets
import selectors
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .cases import canonical
from .suites import digest

SUITE = "perf"
VERSION = 1
GATE_SIZES = (0, 1, 2, 7, 31)
GATE_SEEDS = (0, 1, 2)
TIME_FLOOR = 0.25          # minimum relative slowdown before a time regression is considered
ALLOC_FLOOR = 0.25         # minimum relative allocation increase
ALLOC_BYTES = 32 * 1024    # and minimum absolute increase
LIMITS = {"address_space_mib": 1024, "cpu_s": 30, "wall_s": 60}


@dataclass(frozen=True)
class PerfCase:
    name: str
    function: str
    description: str
    setup: str          # defines make(n, rng) -> args tuple and canon(output) -> JSON-able value
    reference: str
    control: str        # equivalent output, wasteful resources
    sizes: tuple
    mutates: bool = False
    expect: str = "time"  # what the control is expected to waste: time, alloc or both


def case(name, function, description, setup, reference, control, sizes, mutates=False, expect="time"):
    return PerfCase(name, function, description, setup.strip() + "\n", reference.strip() + "\n",
                    control.strip() + "\n", tuple(sizes), mutates, expect)


CASES = (
    case("barrel-delete", "delete_slice",
         "Delete a slice from a list of blocks in place, as in boltons BarrelList.__delitem__.",
         """
def make(n, rng):
    width = max(1, min(64, n // 8 or 1))
    flat = list(range(n))
    blocks = [flat[i:i + width] for i in range(0, n, width)]
    start = rng.randrange(n + 1) if n else 0
    end = rng.randrange(start, n + 1) if n else 0
    return (blocks, start, end)

def canon(result, args):
    return [x for block in args[0] for x in block]
""", """
def delete_slice(blocks, start, end):
    position, i = 0, 0
    while i < len(blocks):
        block = blocks[i]
        lo, hi = max(start - position, 0), min(end - position, len(block))
        position += len(block)
        if lo < hi:
            del block[lo:hi]
        if not block:
            del blocks[i]
        else:
            i += 1
""", """
def delete_slice(blocks, start, end):
    width = max(len(b) for b in blocks) if blocks else 1
    flat = [x for block in blocks for x in block]
    del flat[start:end]
    blocks[:] = [flat[i:i + width] for i in range(0, len(flat), width)]
""", (20000, 80000, 320000), mutates=True, expect="both"),
    case("dedupe-order", "dedupe", "Remove duplicates keeping first occurrences in order.", """
def make(n, rng):
    return ([rng.randrange(max(1, n // 2)) for _ in range(n)],)

def canon(result, args):
    return result
""", """
def dedupe(items):
    return list(dict.fromkeys(items))
""", """
def dedupe(items):
    out = []
    for item in items:
        if item not in out:
            out.append(item)
    return out
""", (500, 1000, 2000)),
    case("concat-bytes", "concat", "Concatenate byte chunks.", """
def make(n, rng):
    return ([bytes([rng.randrange(256)]) * rng.randrange(1, 64) for _ in range(n)],)

def canon(result, args):
    import hashlib
    return hashlib.sha256(result).hexdigest()
""", """
def concat(chunks):
    return b"".join(chunks)
""", """
def concat(chunks):
    out = b""
    for chunk in chunks:
        out = out + chunk
    return out
""", (2000, 4000, 8000)),
    case("top-k", "top", "Return the k largest values in descending order.", """
def make(n, rng):
    return ([rng.randrange(10 ** 9) for _ in range(n)], 10)

def canon(result, args):
    return result
""", """
import heapq

def top(values, k):
    return heapq.nlargest(k, values)
""", """
def top(values, k):
    return sorted(list(values), reverse=True)[:k]
""", (20000, 80000, 320000), expect="both"),
    case("window-sums", "windows", "Sums of every window of width k.", """
def make(n, rng):
    return ([rng.randrange(-1000, 1000) for _ in range(n)], max(1, n // 20))

def canon(result, args):
    return result
""", """
def windows(values, k):
    if k > len(values):
        return []
    total = sum(values[:k])
    out = [total]
    for i in range(k, len(values)):
        total += values[i] - values[i - k]
        out.append(total)
    return out
""", """
def windows(values, k):
    return [sum(values[i:i + k]) for i in range(len(values) - k + 1)]
""", (2000, 4000, 8000)),
    case("pair-count", "pairs", "Count index pairs i < j whose values sum to a target.", """
def make(n, rng):
    return ([rng.randrange(100) for _ in range(n)], 100)

def canon(result, args):
    return result
""", """
from collections import Counter

def pairs(values, target):
    seen, total = Counter(), 0
    for value in values:
        total += seen[target - value]
        seen[value] += 1
    return total
""", """
def pairs(values, target):
    return sum(1 for i in range(len(values)) for j in range(i + 1, len(values))
               if values[i] + values[j] == target)
""", (250, 500, 1000)),
    case("chunked", "chunks", "Split a list into consecutive chunks of size k.", """
def make(n, rng):
    return (list(range(n)), 7)

def canon(result, args):
    return result
""", """
def chunks(values, k):
    return [values[i:i + k] for i in range(0, len(values), k)]
""", """
def chunks(values, k):
    rest, out = list(values), []
    while rest:
        out.append(rest[:k])
        rest = rest[k:]
    return out
""", (4000, 8000, 16000)),
    case("interval-union", "covered", "Length covered by the union of half-open integer intervals.", """
def make(n, rng):
    spans = []
    for _ in range(n):
        start = rng.randrange(0, 50 * max(n, 1))
        spans.append([start, start + rng.randrange(1, 200)])
    return (spans,)

def canon(result, args):
    return result
""", """
def covered(spans):
    total, end = 0, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total
""", """
def covered(spans):
    return len({i for a, b in spans for i in range(a, b)})
""", (1000, 4000, 16000), expect="both"),
    case("word-frequency", "frequency", "Count words and return the ten most frequent with ties sorted.", """
def make(n, rng):
    words = ["w%d" % rng.randrange(max(1, n // 10)) for _ in range(n)]
    return (" ".join(words),)

def canon(result, args):
    return result
""", """
from collections import Counter

def frequency(text):
    counts = Counter(text.split())
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
""", """
def frequency(text):
    words = text.split()
    counts = {w: words.count(w) for w in set(words)}
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
""", (2000, 4000, 8000)),
    case("membership", "present", "For each query, whether it occurs in the haystack.", """
def make(n, rng):
    haystack = [rng.randrange(4 * max(n, 1)) for _ in range(n)]
    queries = [rng.randrange(4 * max(n, 1)) for _ in range(n)]
    return (haystack, queries)

def canon(result, args):
    return result
""", """
def present(haystack, queries):
    lookup = set(haystack)
    return [q in lookup for q in queries]
""", """
def present(haystack, queries):
    return [q in haystack for q in queries]
""", (1000, 2000, 4000)),
    case("flatten", "flatten", "Concatenate a list of lists.", """
def make(n, rng):
    return ([[rng.randrange(100) for _ in range(rng.randrange(0, 8))] for _ in range(n)],)

def canon(result, args):
    return result
""", """
from itertools import chain

def flatten(lists):
    return list(chain.from_iterable(lists))
""", """
def flatten(lists):
    return sum(lists, [])
""", (2000, 4000, 8000), expect="both"),
    case("merge-sorted", "merge", "Merge two sorted lists.", """
def make(n, rng):
    a = sorted(rng.randrange(10 ** 6) for _ in range(n))
    b = sorted(rng.randrange(10 ** 6) for _ in range(n))
    return (a, b)

def canon(result, args):
    return result
""", """
def merge(a, b):
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        if b[j] < a[i]:
            out.append(b[j])
            j += 1
        else:
            out.append(a[i])
            i += 1
    out.extend(a[i:])
    out.extend(b[j:])
    return out
""", """
def merge(a, b):
    out = []
    a, b = list(a), list(b)
    while a and b:
        out.append(a.pop(0) if a[0] <= b[0] else b.pop(0))
    return out + a + b
""", (2000, 8000, 32000), expect="both"),
)
BY_NAME = {c.name: c for c in CASES}


def suite_digest():
    return digest([SUITE, VERSION, [c.__dict__ for c in CASES], GATE_SIZES, GATE_SEEDS])


RUNNER = r"""
import copy, gc, hashlib, json, platform, random, resource, sys
# Bind the measuring primitives before any candidate code runs, so patching the modules cannot reach them.
from time import perf_counter_ns as clock
from tracemalloc import start as trace_start, stop as trace_stop, get_traced_memory as traced
from json import dumps
write, flush = sys.stdout.write, sys.stdout.flush
cfg = json.load(sys.stdin)
setup = {"__name__": "setup"}
exec(cfg["setup"], setup)
make, canon = setup["make"], setup["canon"]
candidate = {"__name__": "candidate"}
exec(cfg["source"], candidate)
function = candidate[cfg["function"]]
interpreter = {"python": platform.python_version(), "implementation": platform.python_implementation(),
               "machine": platform.machine(), "hash_randomization": sys.flags.hash_randomization}

def digest(value):
    return hashlib.sha256(dumps(value, sort_keys=True, default=repr).encode()).hexdigest()

def emit(result):
    write(cfg["nonce"] + dumps(dict(result, interpreter=interpreter)) + "\n")
    flush()

if cfg["mode"] == "gate":
    out = []
    for n in cfg["sizes"]:
        for seed in cfg["seeds"]:
            args = make(n, random.Random(seed))
            try:
                out.append(digest(canon(function(*args), args)))
            except Exception as exc:
                out.append("error: " + type(exc).__name__)
    emit({"digests": out})
    sys.exit(0)

base = make(cfg["size"], random.Random(cfg["seed"]))
# Every call gets an untouched copy, outside the measured region: a candidate that mutates its inputs must
# never be measured on the leftovers of a previous call.
fresh = lambda: copy.deepcopy(base)  # noqa: E731
args = fresh()
output = digest(canon(function(*args), args))
for _ in range(cfg["warmup"]):
    function(*fresh())
times = []
for _ in range(cfg["repeats"]):
    args = fresh()
    gc.collect()
    gc.disable()
    begin = clock()
    function(*args)
    times.append(clock() - begin)
    gc.enable()
peaks = []
for _ in range(cfg["alloc_repeats"]):
    args = fresh()
    gc.collect()
    trace_start()
    function(*args)
    peaks.append(traced()[1])
    trace_stop()
emit({"output": output, "times_ns": times, "alloc_peaks": peaks,
      "rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
"""
MAX_OUTPUT = 1 << 20  # bytes read from a measuring process before it is killed


def host():
    """Fingerprint of everything that makes timings comparable."""
    cpu = platform.processor()
    try:
        cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                   if line.startswith("model name"))
    except (OSError, StopIteration):
        pass
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "machine": platform.machine(), "system": platform.system(), "cpu": cpu}


class Sandbox:
    """Runs the measuring process. ``docker`` isolates untrusted candidates; ``local`` is for trusted code.

    Isolation protects the host. It does not make the measurements tamper-proof against code written to
    deceive the profiler: the candidate runs in the measuring process (see docs/perf.md).
    """

    def __init__(self, kind="local", image="python:3.12-slim", limits=None, cpu=None):
        if kind not in ("local", "docker"):
            raise ValueError(kind)
        self.kind, self.image, self.limits, self.cpu = kind, image, dict(LIMITS, **(limits or {})), cpu

    def describe(self):
        """Everything about the execution environment that makes measurements comparable."""
        return {"sandbox": self.kind, "image": self.image if self.kind == "docker" else None,
                "limits": self.limits, "cpu": self.cpu}

    def _limit(self):
        os.nice(10)
        mib = self.limits["address_space_mib"] * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mib, mib))
        resource.setrlimit(resource.RLIMIT_CPU, (self.limits["cpu_s"], self.limits["cpu_s"]))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        if self.cpu is not None:
            os.sched_setaffinity(0, {self.cpu})

    def command(self, name):
        # No -I or -E: they would ignore PYTHONHASHSEED. The environment is built from scratch instead.
        python = ["-s", "-S", "-c", RUNNER]
        if self.kind == "local":
            return [sys.executable, *python]
        limits = self.limits
        return ["docker", "run", "--rm", "-i", f"--name={name}", "--pull=never", "--network=none", "--read-only",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", f"--memory={limits['address_space_mib']}m",
                f"--memory-swap={limits['address_space_mib']}m", "--pids-limit=16", "--cpus=1",
                f"--ulimit=cpu={limits['cpu_s']}:{limits['cpu_s']}", "--ulimit=fsize=0:0",
                *([f"--cpuset-cpus={self.cpu}"] if self.cpu is not None else []),
                "--user=65534:65534", "--workdir=/tmp", *[f"--env={k}={v}" for k, v in ENV.items()], self.image,
                "timeout", "-k", "2", str(limits["wall_s"]), "python", *python]

    def run(self, config):
        nonce = "@@" + secrets.token_hex(8) + "@@"
        name = "benchmancer-perf-" + secrets.token_hex(6)
        payload = json.dumps(dict(config, nonce=nonce)).encode()
        with tempfile.TemporaryDirectory() as empty:
            proc = subprocess.Popen(
                self.command(name), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env=dict(ENV, PATH=os.environ.get("PATH", "/usr/bin:/bin")), cwd=empty, start_new_session=True,
                preexec_fn=self._limit if self.kind == "local" else None)
            output, error = self._collect(proc, payload, self.limits["wall_s"] + 15)
            if error and self.kind == "docker":
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
        if error:
            return {"error": error}
        if proc.returncode:
            return {"error": f"exit {proc.returncode}: {output.decode(errors='replace')[-300:]}"}
        lines = [line for line in output.decode(errors="replace").splitlines() if line.startswith(nonce)]
        try:
            return json.loads(lines[-1][len(nonce):])
        except (IndexError, ValueError):
            return {"error": "unreadable output"}

    @staticmethod
    def _collect(proc, payload, deadline):
        """Read at most MAX_OUTPUT bytes before the deadline. Kill the whole process group otherwise."""
        try:
            proc.stdin.write(payload)
            proc.stdin.close()
        except BrokenPipeError:
            pass
        chunks, size, error = [], 0, None
        stop = time.monotonic() + deadline
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                left = stop - time.monotonic()
                if left <= 0:
                    error = "timeout"
                    break
                if not selector.select(min(left, 1.0)):
                    if proc.poll() is not None:
                        break
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_OUTPUT:
                    error = "output limit"
                    break
                chunks.append(chunk)
        if error:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.stdout.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        return b"".join(chunks), error


ENV = {"PYTHONHASHSEED": "0", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "LC_ALL": "C.UTF-8"}


def gate(perf_case, source, sandbox):
    """Functional eligibility: identical canonical outputs on the small fixed inputs."""
    config = {"mode": "gate", "setup": perf_case.setup, "source": source, "function": perf_case.function,
              "sizes": list(GATE_SIZES), "seeds": list(GATE_SEEDS)}
    return sandbox.run(config)


def measure(perf_case, source, size, sandbox, repeats=5, warmup=1, alloc_repeats=3, seed=0):
    config = {"mode": "measure", "setup": perf_case.setup, "source": source, "function": perf_case.function,
              "size": size, "seed": seed, "mutates": perf_case.mutates, "repeats": repeats, "warmup": warmup,
              "alloc_repeats": alloc_repeats}
    return sandbox.run(config)


def spread(samples):
    """Relative spread of repeated samples: (max - min) / median."""
    middle = statistics.median(samples)
    return (max(samples) - min(samples)) / middle if middle else 0.0


def compare(reference, again, candidate):
    """Ratios to the reference for one size, with a noise band from the reference A/A repeat.

    Each argument is a measurement dict. Returns a dict of separate findings.
    """
    if any("error" in m for m in (reference, again)):
        return {"comparable": False, "reason": "reference measurement failed"}
    if "error" in candidate:
        return {"comparable": False, "reason": candidate["error"][:120]}
    ref_time = statistics.median(reference["times_ns"])
    aa = statistics.median(again["times_ns"]) / ref_time if ref_time else 1.0
    noise = max(spread(reference["times_ns"]), spread(again["times_ns"]), abs(aa - 1.0))
    ratio = statistics.median(candidate["times_ns"]) / ref_time if ref_time else None
    band = max(TIME_FLOOR, 3 * noise)
    ref_alloc = statistics.median(reference["alloc_peaks"])
    cand_alloc = statistics.median(candidate["alloc_peaks"])
    alloc_noise = max(spread(reference["alloc_peaks"]), spread(again["alloc_peaks"]),
                      abs(statistics.median(again["alloc_peaks"]) / ref_alloc - 1.0) if ref_alloc else 0.0)
    alloc_band = max(ALLOC_FLOOR, 3 * alloc_noise)
    alloc_ratio = cand_alloc / ref_alloc if ref_alloc else None
    return {
        "comparable": True,
        "equivalent_output": candidate["output"] == reference["output"],
        "time_ratio": round(ratio, 4) if ratio is not None else None,
        "time_noise": round(noise, 4),
        "time_regression": ratio is not None and ratio > 1 + band,
        "time_improvement": ratio is not None and ratio < 1 / (1 + band),
        "alloc_ratio": round(alloc_ratio, 4) if alloc_ratio is not None else None,
        "alloc_bytes": int(cand_alloc - ref_alloc),
        "alloc_noise": round(alloc_noise, 4),
        "alloc_regression": cand_alloc - ref_alloc > ALLOC_BYTES and (
            alloc_ratio is None or alloc_ratio > 1 + alloc_band),
        "rss_kib_delta": candidate["rss_kib"] - reference["rss_kib"],
    }


def growth(measurements, sizes):
    """Median time ratio between consecutive sizes. Empirical only: never a complexity class."""
    times = [statistics.median(m["times_ns"]) if "times_ns" in m else None for m in measurements]
    return [round(b / a, 3) if a and b else None for a, b in zip(times, times[1:])]


def _digests(result):
    digests = result.get("digests")
    return digests if isinstance(digests, list) and all(isinstance(d, str) for d in digests) else None


def evaluate(perf_case, source, sandbox, sizes=None, repeats=5, label="candidate"):
    """Full record for one implementation of one case against the reference."""
    sizes = tuple(sizes or perf_case.sizes)
    record = {"suite": SUITE, "version": VERSION, "suite_sha256": SUITE_SHA256, "case": perf_case.name,
              "implementation": label, "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
              "host": host(), **sandbox.describe(), "repeats": repeats, "sizes": list(sizes)}
    reference_gate = gate(perf_case, perf_case.reference, sandbox)
    candidate_gate = gate(perf_case, source, sandbox)
    expected = _digests(reference_gate)
    inputs = len(GATE_SIZES) * len(GATE_SEEDS)
    if expected is None or len(expected) != inputs or any(d.startswith("error") for d in expected):
        raise RuntimeError(f"{perf_case.name}: reference gate failed: {reference_gate.get('error')}")
    record["interpreter"] = reference_gate.get("interpreter")
    found = _digests(candidate_gate)
    if found is None or len(found) != inputs:
        # A missing or shortened answer is a failed gate, never a vacuous pass.
        mismatches = None
    else:
        mismatches = sum(a != b for a, b in zip(expected, found))
    record["eligible"] = mismatches == 0
    record["gate"] = {"inputs": inputs, "mismatches": mismatches, "error": candidate_gate.get("error")}
    if not record["eligible"]:
        # Functionally wrong code is never compared on resources.
        record["comparisons"] = []
        return record
    references, candidates, comparisons = [], [], []
    for size in sizes:
        ref = measure(perf_case, perf_case.reference, size, sandbox, repeats)
        cand = measure(perf_case, source, size, sandbox, repeats)
        again = measure(perf_case, perf_case.reference, size, sandbox, repeats)
        references.append(ref)
        candidates.append(cand)
        finding = compare(ref, again, cand)
        finding["size"] = size
        if finding.get("comparable"):
            finding.update(
                time_ns=int(statistics.median(cand["times_ns"])),
                reference_time_ns=int(statistics.median(ref["times_ns"])),
                alloc_peak=int(statistics.median(cand["alloc_peaks"])),
                reference_alloc_peak=int(statistics.median(ref["alloc_peaks"])),
                rss_kib=cand["rss_kib"])
        comparisons.append(finding)
    record["comparisons"] = comparisons
    mismatched = [c["size"] for c in comparisons if c.get("comparable") and not c["equivalent_output"]]
    if mismatched:
        # Passing the small gate is not enough: a wrong output on a measured workload is a functional failure.
        record["eligible"] = False
        record["gate"]["workload_mismatch"] = mismatched
    record["growth"] = {"candidate": growth(candidates, sizes), "reference": growth(references, sizes)}
    return record


def verdict(record):
    """Separate flags. ``None`` means not measured; ``incomplete`` means some size could not be compared."""
    if not record["eligible"]:
        workload = bool(record["gate"].get("workload_mismatch"))
        return {"functional": "fail_workload" if workload else "fail", "time": None, "alloc": None,
                "coverage": None}
    comparisons = record["comparisons"]
    comparable = [c for c in comparisons if c.get("comparable")]
    coverage = f"{len(comparable)}/{len(comparisons)}"
    if not comparable:
        return {"functional": "pass", "time": "incomparable", "alloc": "incomparable", "coverage": coverage}
    partial = len(comparable) < len(comparisons)
    time_flag = ("regression" if any(c["time_regression"] for c in comparable) else
                 "improvement" if all(c["time_improvement"] for c in comparable) else "within_noise")
    alloc_flag = "regression" if any(c["alloc_regression"] for c in comparable) else "within_noise"
    if partial:
        # Never present a clean verdict when a size failed: the failure may be the regression.
        time_flag = time_flag if time_flag == "regression" else "incomplete"
        alloc_flag = alloc_flag if alloc_flag == "regression" else "incomplete"
    return {"functional": "pass", "time": time_flag, "alloc": alloc_flag, "coverage": coverage}


COMPARABILITY = ("host", "interpreter", "suite_sha256", "sandbox", "image", "limits", "cpu", "repeats")


def comparable_records(records):
    """Keep records measured under the first record's conditions. Report the rest as excluded."""
    if not records:
        return [], []
    key = lambda r: canonical([r.get(k) for k in COMPARABILITY])  # noqa: E731
    first = key(records[0])
    kept = [r for r in records if key(r) == first]
    return kept, [r for r in records if key(r) != first]


def energy_coverage(telemetry_path):
    """GPU energy coverage of an agent run. It measures inference, never the patch's own runtime."""
    data = json.loads(Path(telemetry_path).read_text())
    attempts = data.get("attempts", {})
    covered = sum(1 for v in attempts.values() if "energy_wh" in v)
    return {"attempts": len(attempts), "with_energy": covered, "interval_s": data.get("interval_s"),
            "timing": data.get("timing")}


def _ratio(value):
    return "—" if value is None else f"{value:.2f}×"


def report(records, energy=None):
    records, excluded = comparable_records(records)
    out = [f"# Eficiencia del código (suite {SUITE} v{VERSION})", "",
           "Cada columna es independiente: funcionalidad, tiempo, asignación Python y RSS del proceso de medida. "
           "Los cocientes comparan con la referencia en el mismo host y la misma invocación, en el tamaño indicado. "
           "La banda de ruido sale de repetir la referencia (A/A). El crecimiento es el cociente de tiempos entre "
           "tamaños consecutivos y no indica una clase de complejidad. «Medidas» cuenta los tamaños comparables.", ""]
    if records:
        conditions = {k: records[0].get(k) for k in COMPARABILITY if k != "suite_sha256"}
        out.append("Condiciones: " + canonical(conditions))
    if excluded:
        out.append(f"Excluidos por condiciones de medida distintas: {len(excluded)} registros.")
    out += ["", "| Caso | Implementación | Funcional | Medidas | Tamaño | Tiempo | Ruido | Asignación | RSS Δ KiB | "
            "Crecimiento impl. / ref. | Tiempo | Asignación |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|"]
    for r in records:
        v = verdict(r)
        last = next((c for c in reversed(r["comparisons"]) if c.get("comparable")), None)
        grow = r.get("growth") or {}
        out.append(
            f"| {r['case']} | {r['implementation']} | {v['functional']} | {v['coverage'] or '—'} | "
            f"{last['size'] if last else '—'} | {_ratio(last and last['time_ratio'])} | "
            f"{'—' if not last else format(last['time_noise'], '.0%')} | {_ratio(last and last['alloc_ratio'])} | "
            f"{'—' if not last else last['rss_kib_delta']} | {', '.join(map(str, grow.get('candidate', []))) or '—'} / "
            f"{', '.join(map(str, grow.get('reference', []))) or '—'} | {v['time'] or '—'} | {v['alloc'] or '—'} |")
    failed = [(r["case"], c["size"], c.get("reason")) for r in records for c in r["comparisons"]
              if not c.get("comparable")]
    if failed:
        out += ["", "Tamaños sin comparación: " + "; ".join(f"{case} {size}: {reason}" for case, size, reason in failed)]
    if energy:
        out += ["", "## Cobertura de energía de la GPU", "",
                f"Intentos con muestras de energía: {energy['with_energy']}/{energy['attempts']} "
                f"(intervalo {energy['interval_s']} s, tiempos {energy['timing']}). Esta energía corresponde a la "
                "inferencia del agente, no a la ejecución del parche, y no se combina con las métricas anteriores."]
    return "\n".join(out) + "\n"


SUITE_SHA256 = suite_digest()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m benchmancer.perf", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="Gate the references and controls offline")
    chk.add_argument("--only", nargs="+", choices=BY_NAME)
    go = sub.add_parser("run", help="Measure controls or candidates against the references")
    go.add_argument("--out", required=True, help="New JSONL file")
    go.add_argument("--only", nargs="+", choices=BY_NAME)
    go.add_argument("--candidate", action="append", default=[], metavar="CASE=FILE",
                    help="Python source defining the case's function. Untrusted code needs --sandbox docker")
    go.add_argument("--controls", action="store_true", help="Measure the wasteful controls (self-test)")
    go.add_argument("--sandbox", choices=("local", "docker"), default=None)
    go.add_argument("--image", default="python:3.12-slim")
    go.add_argument("--repeats", type=int, default=5)
    go.add_argument("--cpu", type=int, help="Pin each measuring process to this CPU")
    go.add_argument("--quick", action="store_true", help="Use only the smallest size of each case")
    rep = sub.add_parser("report")
    rep.add_argument("runs", nargs="+")
    rep.add_argument("--telemetry", help="telemetry.json of an agent run, for energy coverage only")
    args = parser.parse_args(argv)
    if args.command == "check":
        sandbox = Sandbox("local")
        problems = []
        for perf_case in (BY_NAME[n] for n in args.only or BY_NAME):
            ref, ctl = gate(perf_case, perf_case.reference, sandbox), gate(perf_case, perf_case.control, sandbox)
            if "error" in ref or "error" in ctl or ref["digests"] != ctl["digests"] or any(
                    d.startswith("error") for d in ref["digests"]):
                problems.append(perf_case.name)
        print("\n".join(f"{p}: reference and control disagree" for p in problems) or f"{len(CASES)} cases OK")
        return 1 if problems else 0
    if args.command == "report":
        rows = []
        for path in args.runs:
            rows += [json.loads(line) for line in Path(path).read_text().splitlines()]
        sys.stdout.write(report(rows, energy_coverage(args.telemetry) if args.telemetry else None))
        return 0
    if args.repeats < 3:
        parser.error("use at least three repeats")
    jobs = []
    for item in args.candidate:
        name, _, path = item.partition("=")
        if name not in BY_NAME:
            parser.error(f"unknown case {name}")
        jobs.append((BY_NAME[name], Path(path).read_text(), f"candidate:{Path(path).name}"))
    if args.controls:
        jobs += [(c, c.control, "control") for c in CASES if not args.only or c.name in args.only]
    if not jobs:
        parser.error("nothing to measure: pass --controls or --candidate")
    kind = args.sandbox or ("docker" if args.candidate else "local")
    if args.candidate and kind == "local":
        print("warning: running candidate code without a container", file=sys.stderr)
    sandbox = Sandbox(kind, args.image, cpu=args.cpu)
    with open(args.out, "x", encoding="utf-8") as out:
        for perf_case, source, label in jobs:
            sizes = perf_case.sizes[:1] if args.quick else perf_case.sizes
            record = evaluate(perf_case, source, sandbox, sizes, args.repeats, label)
            print(canonical(record), file=out, flush=True)
            print(perf_case.name, label, canonical(verdict(record)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
