# Qwen4 and NemoChonk Nano · 20–21 December 2026

[Paired report and all verdicts](final.md) · [Multidimensional audit](audit.md) · [Earlier OpenCode and direct API pilots](pilots.es.md) · [Methodology](../../docs/methodology.md)

The matrix contains 200 scored attempts. Each configuration faced the same 50 tasks, with 21 from boltons, 16 from more-itertools and 13 from Click. The primary metric is successful delivery within budget. There are no unresolved infrastructure errors in the scored set.

| Model | Requested effort | OpenCode | Workflows | Total | Timeout | Median |
|---|---|---:|---:|---:|---:|---:|
| Qwen4 | low | 26/35 | 15/15 | 41/50 | 1 | 30.7 s |
| Qwen4 | high | 30/35 | 12/15 | 42/50 | 1 | 33.3 s |
| NemoChonk Nano | low | 25/35 | 14/15 | 39/50 | 8 | 48.0 s |
| NemoChonk Nano | high | 21/35 | 11/15 | 32/50 | 11 | 95.3 s |

For Qwen4, moving from low to high recovered four tasks and lost three. All three losses were in planning. For NemoChonk, high recovered two and lost nine. The [case table](final.md) distinguishes a valid patch delivered too late from a patch that failed tests. These are paired observations from a single pass.

## Multidimensional audit

The [derived audit](audit.md) replays every retained private trace with scoring v1 and reproduces all 200 strict verdicts. The table above is unchanged. Three Qwen4 high planning failures (`plan-table`, `plan-slices` and `plan-paths`) contained the correct JSON inside a fenced block followed by a summary. They count as semantic passes and format failures. Qwen4 produced seven valid patches that exceeded the request or time budget, four at low effort and three at high. NemoChonk produced one, `negative-index` at low. NemoChonk's two `invalid_tool` cases called `functions.historial` and `functions.ensayo`, names that do not exist, and never answered, so their semantics remain unknown. The upper bounds in the audit are hypothetical and are not observed scores.

## Environment and comparability

- Both configurations used Tintero HIP on an AMD Radeon AI PRO R9700 with 32 GB of VRAM, OpenCode 2.5.1 and the same Docker image. The manifests record the image ID and task definitions.
- Qwen4 35B-A3B used IQ3_XXS, revision `01594f53`, with three-step MTP. NemoChonk Nano 95B-A7B Preview used DMix-Q2_K, revision `d69318de`, with MTP disabled. Tokenizers, templates, quantization and server behavior differ. Output counts marked ≥ omit calls missing usage data.
- Both used temperature zero and an 8,192-token output ceiling per request. The runner requested low and high reasoning. The model determines the actual reasoning budget. Code tasks allowed 40 requests and 360 seconds. Workflow tasks allowed 16 actions and 18 requests including delegated calls.
- The three low-effort OpenCode pilot repairs per model used the same fixtures and limits. They appear once in the matrix. The synthetic pilot and 2,010 exploratory checks per model are separate from the score. The exploratory checks were devised after seeing some patches.
- The models ran in separate batches. A host-side thermal monitor stopped work at 97 °C in an early phase and at 100 °C twice in later phases. Incomplete attempts were retried. The last eight attempts peaked at 93 °C. These readings refer to the GPU hotspot.
- The monitored NemoChonk windows contained 641 completed cooling pauses totaling about 31 min 15 s, including work interrupted before scoring. The phase counts were 48, 585 and 8. Pauses during an attempt consumed wall time and could affect timeouts. The final batch also had 20-second waits between attempts outside the timer. Subtracting the full cooling time from scored latency would be misleading. The monitor was external to Benchmancer.

## Rebuild the comparison

From the repository root, run the following command and compare stdout with [final.md](final.md).

```bash
python3 -m benchmancer.matrix_report results/2026-12-21/qwen4 results/2026-12-21/nemochonk-nano
```

| Configuration | Inputs | Per-case data |
|---|---|---|
| Qwen4 | [Protocol](qwen4/protocol.json) | [100 scores](qwen4/scores.jsonl) |
| NemoChonk Nano | [Protocol](nemochonk-nano/protocol.json) | [100 scores](nemochonk-nano/scores.jsonl) |

The exports preserve score and usage metadata. They omit generated code, complete messages, tool arguments, machine paths and raw logs. They support recalculating the report. Independent regrading requires a fresh run with locally retained patches.

## Retrospective efficiency analysis

[Dashboard instructions and methodology](../../docs/efficiency.md) · [Qwen4 GPU aggregates](qwen4/telemetry.json) · [NemoChonk GPU aggregates](nemochonk-nano/telemetry.json)

Each time and output cost below includes unsuccessful attempts over all 50 cases. The energy columns use the **same 18 coding problems** with usable power in all four configurations. All workflow cases dropped out of this energy comparison. The 10-second sampling interval favors longer attempts and several gaps further reduce coverage. The GPU measurements are estimates.

| Configuration | s/success | Output tokens/success | r(time, pass) | Power coverage | Successes on 18 | GPU Wh/success | r(Wh, pass) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Qwen4 low | 82.2 | ≥14,690 | −0.70 | 28/50 | 13 | 8.10 | −0.71 |
| Qwen4 high | 89.9 | ≥16,342 | −0.45 | 31/50 | 16 | 6.29 | −0.40 |
| NemoChonk low | 142.9 | ≥8,501 | −0.69 | 40/50 | 14 | 9.99 | −0.72 |
| NemoChonk high | 237.6 | ≥13,786 | −0.57 | 42/50 | 10 | 18.73 | −0.67 |

The original run predates native timestamps. We reconstructed OpenCode starts using the birth time of the original event stream file, opened as the timed stage started. Workflow starts use the evidence file modification time just before the request loop. Each end uses the recorded elapsed time. The raw archives remained on the original machine. Neither these times nor the Prometheus series are part of the public export.

The earlier, reused low-effort pilot also appears in these aggregates. Prometheus sampled a **104 °C** hotspot during NemoChonk's BarrelList pilot on December 20, before the later monitoring windows described above. Qwen4's IndexedSet pilot reached 100 °C. These readings are historical observations from the exporter. The external thermal guard and the 93 °C peak in the final batch concern later periods.
