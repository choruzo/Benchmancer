# Recomputing a LongServe report

Use Python 3.10+ and the local [case](longserve-cases.md), [HTTP](longserve-http.md)
and [sampling](longserve-sensors.md) modules. The report opens files for reading
only. It makes no requests and never loads a model.

From a checkout, run `python3 -m unittest discover -s tests -p test_longreport.py`.
With the installed package and the `py` and `work` variables from the
[collection example](longserve.md#collect-on-a-dedicated-instance), write a new
summary outside the raw directory.

```sh
"$py" -I -m benchmancer.longserve report "$work/run-01" --out "$work/recomputed.json"
cmp "$work/summary.json" "$work/recomputed.json"
```

Use the [receipt verifier](longserve.md#check-a-closed-collection) to check the
collection against the original plan, corpus and run settings.

## Input contract

Supply a directory with `manifest.json` and `cases.jsonl`, `groups.jsonl`,
`requests.jsonl` and `events.jsonl`. Include `resource-samples.jsonl` and
`activity.jsonl` if sampling was enabled. Keep the directory private.

The manifest fixes the wave plan. A wave is one scheduled group of sessions.
The report joins cases, events and requests by request ID and checks group,
session, case identity, rendered length, evidence positions and recorded scores.
It rejects duplicate, orphaned or contradictory rows. A failed stream may be a
prefix of a valid event trace. Its timestamps and visible content must still agree.
Earlier complete responses can omit `submitted`. A failed response needs that flag.
A planned wave without a group is listed in `missing_groups`. The report cannot
reconstruct missing records or verify native flags from a profile name.

## Denominators

- `planned_requests` includes unstarted sessions. `attempts` and `observed_seconds`
  count HTTP writes completed by the client, including submitted failures. A broken
  barrier remains visible in `status_counts` and contributes no attempt.
- `individual_passed` requires strict grading, cache agreement and an OK response.
  `passed` counts these successes only in a valid wave. A group can close as
  `complete` yet include a truncation. Invalid waves have no aggregate throughput
  or correct-task rate.
- Valid-wave rates use elapsed wall time from the earliest client start to the
  last response. Latency quantiles use nearest rank. Treat p95 below 200 and
  p99 below 1,000 observations as exploratory. Repeats and siblings are correlated.
- `acceptance` pools accepted and offered drafts from valid waves.
  `observed_acceptance` pools all responses with checked terminal counters,
  including truncated answers and valid siblings of failed requests.
  Missing rates stay null. Server rates and HTTP token counts can differ.
- A cancellation can extend resource observation through `drain_end_ns` without
  extending client latency. A local disconnect alone cannot establish native STOP.
- Cold single-session evaluation lookups at the designated depths are grouped by
  window, language and depth. Every submitted repeat must pass for a seed to pass.
  Any unsent repetition, even of an observed seed, blocks sufficiency. At least
  30 distinct observed seeds, no invalid attempts and a Wilson 95% lower bound of
  0.8 are also required. This is a per-cell screen, not a deployment guarantee.
