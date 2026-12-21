# Code efficiency and resource regressions (perf v1)

[Methodology](methodology.md) · [Efficiency of the agent](efficiency.md) · [Source](../benchmancer/perf.py)

A patch can pass every functional test and still allocate or compute far more than needed. In the BarrelList pilot, two patches gave the same results with very different temporary allocations. This opt-in suite measures that separately from correctness, from the agent's own inference cost and from the strict score.

## Cases

[perf.py](../benchmancer/perf.py) defines 12 cases. Each case has a reference implementation and a wasteful control. The control returns the same canonical output, but it wastes time, allocation or both. Workloads are generated deterministically from a seed at three sizes.

| Case | Waste in the control | Sizes |
|---|---|---|
| `barrel-delete` | Flattens and rebuilds every block to delete a slice, like the BarrelList regression | 20k, 80k, 320k |
| `dedupe-order` | List membership in a loop | 500, 1k, 2k |
| `concat-bytes` | Repeated `bytes` concatenation | 2k, 4k, 8k chunks |
| `top-k` | Sorts a full copy for 10 values | 20k, 80k, 320k |
| `window-sums` | Re-sums every window | 2k, 4k, 8k |
| `pair-count` | Nested loops | 250, 500, 1k |
| `chunked` | Re-slices the remainder | 4k, 8k, 16k |
| `interval-union` | Materialises every covered integer | 1k, 4k, 16k intervals |
| `word-frequency` | `list.count` per distinct word | 2k, 4k, 8k words |
| `membership` | List instead of set lookups | 1k, 2k, 4k |
| `flatten` | `sum(lists, [])` | 2k, 4k, 8k lists |
| `merge-sorted` | Copies both inputs and pops from the front | 2k, 8k, 32k |

`python3 -m benchmancer.perf check` confirms that each reference and its control agree on the functional gate. The gate covers sizes 0, 1, 2, 7 and 31 with three seeds. `suite_sha256` digests every case. A test pins it.

## Measurement

Each implementation runs in its own subprocess for each size.

1. **Functional gate first.** The candidate must return exactly one canonical output per gate input, and every output must match the reference. A missing or shortened answer fails the gate. Ineligible code is never compared on resources. Each measured workload also compares the canonical output digest. A mismatch on any measured size makes the record ineligible as well (`fail_workload`), because the small gate alone can be passed by special-casing small inputs.
2. **Wall time.** After one warm-up, `repeats` calls (default 5, minimum 3) run with the garbage collector disabled. The median is used. Every call receives a fresh deep copy of its inputs outside the timer, so a candidate that mutates its arguments is never measured on what a previous call left behind.
3. **Python allocation peak.** `tracemalloc` peak over three separate calls, never during timing.
4. **Process RSS.** `ru_maxrss` of the measuring process. It includes the interpreter. The record keeps the absolute value, and the report shows the difference from the reference.

The reference is measured twice for each size (A/A). The time noise band is the largest of the two relative spreads, `(max - min) / median`, and the A/A median deviation. A time regression requires a ratio above `1 + max(25 %, 3 × noise)`. An allocation regression requires at least 32 KiB more and a ratio above `1 + max(25 %, 3 × allocation noise)`. Growth is the median time ratio between consecutive sizes for the candidate and the reference. It is reported as an empirical ratio. No complexity class is asserted from timing.

## Host protection

Measuring processes run one at a time with single-threaded math libraries and `PYTHONHASHSEED=0`. The interpreter runs without `-I` or `-E`, which would ignore that variable, and with a clean environment, so hash randomisation is really off. Each record reports this. A process may print at most 1 MiB. Beyond that, or past the wall-clock limit, its whole process group is killed. A Docker container is also removed by name.

| Limit | `--sandbox local` (trusted code) | `--sandbox docker` (default for candidates) |
|---|---|---|
| Priority | `nice 10` | Docker scheduling, 1 CPU (`--cpus=1`) |
| Memory | 1 GiB address space (`RLIMIT_AS`) | 1 GiB memory cgroup, no swap |
| CPU time | 30 s (`RLIMIT_CPU`) | 30 s (`--ulimit cpu`) |
| Wall clock | 60 s, then the process group is killed | `timeout -k 2 60` inside, 75 s outside, then `docker rm -f` |
| Files | No writes (`RLIMIT_FSIZE=0`) | Read-only root, no writes (`--ulimit fsize=0`) |
| Network | Host | None |
| Pinning (`--cpu N`) | `sched_setaffinity` | `--cpuset-cpus` |

Tests confirm that a 2 GiB allocation, an endless loop and unbounded output all end as measurement errors. A Docker test runs with `BENCHMANCER_DOCKER_PERF=1`.

### Threat model

Isolation protects the host. It does not make measurements tamper-proof against code written to deceive the profiler, because the candidate runs inside the measuring process. The runner reduces accidental interference. It loads the case setup and the candidate in separate namespaces, so a candidate cannot replace `make` or `canon`. It binds the clock, `tracemalloc` and output functions before loading the candidate, so patching those modules has no effect. It marks its result line with a random nonce. Benchmark patches are assumed to be honest attempts, possibly buggy or wasteful. A deliberately adversarial candidate needs manual review.

## Running

```bash
python3 -m benchmancer.perf check
python3 -m benchmancer.perf run --controls --out build-quality/perf-controls.jsonl
python3 -m benchmancer.perf run --candidate barrel-delete=patch_delete.py --out build-quality/perf-a.jsonl
python3 -m benchmancer.perf report build-quality/perf-a.jsonl --telemetry results/2026-12-21/qwen4/telemetry.json
```

A candidate file defines the case's function, for example `delete_slice(blocks, start, end)`. The existing [OpenCode probes](methodology.md#rechecking-the-opencode-pilot) still measure real boltons patches in Docker.

## Reporting

The report has separate columns for:

- functional eligibility;
- measured coverage, the number of comparable sizes;
- the size used for the ratios;
- time ratio and noise band;
- allocation ratio;
- RSS difference;
- growth;
- time and allocation verdicts.

There is no composite score. If any size could not be compared, for example after a timeout, the verdict is `incomplete` unless another size already shows a regression. The report lists each failed size and its reason. Records measured under other conditions are listed as excluded and never compared. Those conditions are the host fingerprint, the interpreter that actually ran (inside the container for Docker), the suite digest, sandbox, image, limits, CPU pinning and repeats. `--telemetry` adds the GPU energy coverage of an agent run, for example 59 of 100 attempts in the published Qwen4 run. That energy measures model inference, not the patch, so it is never combined with code metrics.

## Validation

- Unit tests always run the deterministic checks:
  - The BarrelList control gives equal outputs with more than 50 times the reference's peak allocation.
  - A/A allocation stays within 5 %.
  - Every control with allocation waste is flagged.
  - A wrong candidate is ineligible, including one that is right only on the small gate inputs or that answers the gate with a shortened list.
  - A candidate cannot replace the setup, the clock or `tracemalloc`.
  - The resource limits stop runaway code.
- Wall-clock tests need a quiet host. They check that every control is a time regression at its largest size and that the reference A/A is not. Run them with `BENCHMANCER_PERF_TESTS=1`.
