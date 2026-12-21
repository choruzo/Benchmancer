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

1. **Functional gate first.** The candidate's canonical outputs must match the reference on every gate input. Ineligible code is never compared on resources. On every measured workload, the canonical output digest is also compared and reported as `equivalent_output`.
2. **Wall time.** After one warm-up, `repeats` calls (default 5, minimum 3) run with the garbage collector disabled. The median is used. Mutating cases use a fresh deep copy outside the timer.
3. **Python allocation peak.** `tracemalloc` peak over three separate calls, never during timing.
4. **Process RSS.** `ru_maxrss` of the measuring process. It includes the interpreter and is reported only as a difference from the reference.

The reference is measured twice for each size (A/A). The time noise band is the largest of the two relative spreads, `(max - min) / median`, and the A/A median deviation. A time regression requires a ratio above `1 + max(25 %, 3 × noise)`. An allocation regression requires at least 32 KiB more and a ratio above `1 + max(25 %, 3 × allocation noise)`. Growth is the median time ratio between consecutive sizes for the candidate and the reference. It is reported as an empirical ratio. No complexity class is asserted from timing.

## Host protection

Measuring processes run with `nice 10`, a 1 GiB address-space limit, 30 s of CPU, a 60 s wall-clock limit, `PYTHONHASHSEED=0` and single-threaded math libraries. They run one at a time. `--cpu N` pins them to one core. Untrusted candidate code runs in Docker by default (`--sandbox docker`: no network, read-only, 1 CPU, memory cap, unprivileged user). `--sandbox local` is for trusted references and controls. A test confirms that a 2 GiB allocation and an endless loop both end as measurement errors.

## Running

```bash
python3 -m benchmancer.perf check
python3 -m benchmancer.perf run --controls --out build-quality/perf-controls.jsonl
python3 -m benchmancer.perf run --candidate barrel-delete=patch_delete.py --out build-quality/perf-a.jsonl
python3 -m benchmancer.perf report build-quality/perf-a.jsonl --telemetry results/2026-12-21/qwen4/telemetry.json
```

A candidate file defines the case's function, for example `delete_slice(blocks, start, end)`. The existing [OpenCode probes](methodology.md#rechecking-the-opencode-pilot) still measure real boltons patches in Docker.

## Reporting

The report has separate columns for functional eligibility, time ratio, noise band, allocation ratio, RSS difference, growth and time and allocation verdicts. There is no composite score. Records from a different host fingerprint (Python, implementation, machine, OS and CPU model) or suite digest are listed as excluded and never compared. `--telemetry` adds the GPU energy coverage of an agent run, for example 59 of 100 attempts in the published Qwen4 run. That energy measures model inference, not the patch, so it is never combined with code metrics.

## Validation

- Unit tests always run the deterministic checks:
  - The BarrelList control gives equal outputs with more than 50 times the reference's peak allocation.
  - A/A allocation stays within 5 %.
  - Every control with allocation waste is flagged.
  - A wrong candidate is ineligible.
  - The resource limits stop runaway code.
- Wall-clock tests need a quiet host. They check that every control is a time regression at its largest size and that the reference A/A is not. Run them with `BENCHMANCER_PERF_TESTS=1`.
