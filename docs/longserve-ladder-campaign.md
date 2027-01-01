# LS-03 physical campaign: proposal

> **Status: pending explicit operator approval. Not executed.** Nothing in this
> document has been run. Do not start any part of it, including the pilot, without a
> specific approved window. Approval of LS-01 or LS-02 does not cover it.

This proposal measures the [LS-03 ladder](longserve-ladder.md) on the same Tintero
deployment as the LS-01 sweep. It is bounded by the frozen plan in
[`examples/ls03`](../examples/ls03). `python3 -m benchmancer.ladder check examples/ls03`
reproduces it, and `ladder.estimate()` derives every figure below.

## Prerequisite: collector integration

The LongServe collector cannot yet submit ladder tasks. `longserve.read_plan` and
`verify_longserve` accept only `longcases.FAMILIES`. The report also grades with
`explain=` only for `diagnose`. Integrating the ladder needs a separate, reviewed PR
that changes `long*.py`:

- dispatch ladder families to `ladder.scenario` in `Case` and `scenario`, keeping v1
  and LS-02 bytes unchanged (the snapshot tests stay as they are)
- pass `explain=True` for `regression` and `consolidate`, and call `ladder.assess` in the report
- include `ladder.py` and the rubric in the manifest `modules` set
- refreeze `examples/ls03` against the new module set

That PR changes the module digests. Therefore:

- **Collect LS-02 first**, with the checkout whose digests match its freeze record, or tag
  an LS-02 release before the integration merges.
- Verify 0.2.0 runs with `v0.2.0` and LS-02 runs with their own release.

The campaign must use a tagged release that contains the integration.

## Plan

| Block | Cells | Waves (1 request each) | Windows | Estimate | ×1.5 |
|---|---|---|---|---|---|
| Pilot | 19 variants at 8K and 32K, depth 50, plus 8 Spanish bases at 8K | 46 | 8K, 32K | 0.15 h | 0.22 h |
| Primary | 19 variants × depths 5, 50, 95 at 32K, plus 8 Spanish bases at 32K depth 50 | 650 | 32K | 2.69 h | 4.03 h |
| Extension | 8 bases and their 8 `_plain` controls at 8K depth 50; 8 bases at 128K depth 50 | 240 | 8K, 128K | 1.27 h | 1.90 h |
| **Evaluation total** | 89 cells × 10 seeds | **890** | | **3.95 h** | **5.93 h** |

- The seeds are 10 fresh seven-digit evaluation seeds and one pilot seed, drawn from
  `ladder-1/eval` and `ladder-1/pilot` and disjoint from each other. Pilot and evaluation
  background files are disjoint by digest. Pilot results never count toward evaluation.
- The order is shuffled with `ORDER_SEED`. Waves that share a background order (the same
  instance with different controls or languages) are more than 12 waves apart. This
  reduces prefix-cache carry-over in cold waves.
- The estimate is serial. It uses the sweep's median TTFT (8K 1.8 s, 32K 7.4 s,
  128K 31.1 s), output at 200 token/s (40–55 tokens, or 220 with an explanation),
  5 s of padding and a 2 s allowance per wave. 32K waves take 68% of the time and
  128K waves 22%.
- There are 59 preregistered contrasts, listed in the freeze record:
  - distractors: `_plain` vs base at each depth, paired
  - language: `en` vs `es`, paired
  - length: 8K vs 32K and 32K vs 128K, paired
  - position: depth 5 vs 95, unpaired
  - abstention: false abstention on the base and unwarranted answers on `_gap`
- Use paired McNemar and Wilson/Newcombe intervals, as in LS-02. Report every
  [grading dimension](longserve-ladder.md#grading) separately. Never merge them into one score.
- Explanations: 230 evaluation responses (100 `regression`, 130 `consolidate`) need the
  blinded human rubric items H1–H4. Plan about 2 minutes each (about 8 hours of review)
  or a sampled subset chosen before unblinding.

## Resources and production impact

- **VRAM.** The sweep peaked at about 28.9 of 32 GB with windows up to 128K, and this
  plan does not exceed 128K. Stop above 31 GB.
- **Host memory and swap.** Follow the LS-02 limits. Start only with swap activity under
  control. Stop if available memory falls below 2 GB or swap use grows by more than
  256 MiB. The collector itself needs a few hundred MB.
- **Disk.** At the sweep's 37.6 KB per wave, expect about 33 MB for the evaluation
  (98 MB at three times that rate) and 1.7 MB for the pilot. Add 12.5 MB of corpus and
  any optional host samples. Reserve at least 1 GB.
- **Dedicated instance.** The runner needs an idle server with no other traffic. Never
  point it at production (`127.0.0.1:8086`). A second instance does not fit in the
  remaining VRAM, so production must be stopped during each window. Do not change the
  power cap (250 W), memory, swap or services. Record them as found.
- **Windows.**
  1. Pilot and gate review: about 15 minutes plus setup.
  2. Primary: about 2.7 h (4.0 h pessimistic).
  3. Extension: about 1.3 h (1.9 h pessimistic).

  Each window also needs setup and `verify_longserve` time. Record the model and weight
  digests, tokenizer, template, engine version, context, cache slots and power cap with
  every run.

## Pilot gate

Proceed to evaluation only if all of the following hold, then ask the operator again:

- All 46 pilot waves prepare with the server tokenizer, with no `insufficient room` error at 8K.
- No answer is truncated at the 512-token reserve.
- The receipt verifies.
- The operator or reviewer has read one prompt per family and language and found no
  ambiguity. A problem requires `ladder-2` and a new freeze, never a silent edit.

The gate never uses accuracy.

## Stopping criteria

The runner stops by itself on interference, capacity changes, foreign receipts and
transport failures. The operator also stops between waves on any of the following:

- a preparation failure, `cache_mismatch` on a cold wave, or a truncated answer
- VRAM, memory or swap beyond the limits above, a power cap other than 250 W, or GPU
  temperature beyond the operator's limit
- three consecutive waves with TTFT above twice the planned median for their window
- elapsed time above 1.5 times the block estimate, or the end of the approved window
- any unexpected request on the instance, or any sign that production traffic reached it

Never stop, extend or repeat waves because of observed accuracy. To resume, keep the
partial run and start a new run directory with the remaining waves of the frozen plan.

## Open decisions

1. Approve or reject the collector integration PR. It changes `long*.py`, so decide
   whether LS-02 is collected before it.
2. Approve the pilot window, then separately the primary and extension windows.
3. Decide whether to keep 10 seeds per cell, or use fewer cells with 30 seeds for a
   later certification-grade subset. This plan cannot certify any cell.
4. Decide who scores the human rubric items, and whether to score all 230
   explanations or a preregistered sample.
5. `longcases._position` can reject a valid prompt when a REF's token bytes match at an
   unaligned offset ([details](longserve-ladder.md#rendering-and-offline-checks)). It fails
   safely, with a preparation error and never a wrong grade. Fixing it changes
   `longcases.py` and therefore the module set, so decide whether to include it in the
   integration PR.
6. Decide whether the 8K extension is worth its time if the pilot shows preparation failures there.
