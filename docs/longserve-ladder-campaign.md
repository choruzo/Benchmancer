# LS-03 physical campaign: proposal

> **Status: the `ladder-11` plan is a candidate, pending an independent review and explicit
> operator approval. Not executed.** `ladder-11` is the final review round of this phase under
> the operator's cap. Nothing in this
> document has been run. Do not start any part of it, including the pilot, without a
> specific approved window. Approval of LS-01 or LS-02 does not cover it.

This proposal measures the [LS-03 ladder](longserve-ladder.md) on the same Tintero
deployment as the LS-01 sweep. It is bounded by the frozen plan in
[`examples/ls03`](../examples/ls03). `python3 -m benchmancer.ladder check examples/ls03`
reproduces it, and `ladder.estimate()` derives every figure below.

## Campaign rule

The operator's rule for this phase (2027-01-02), also in the freeze record (`campaign_rule`)
and in the rubric:

> If the ladder-11 review finds a blocker, the affected variant or family (according to the real scope of the problem) is excluded from the initial campaign, keeps its implementation as experimental, is documented as a limitation, and contributes nothing to certification scores. No ladder-12 in this phase.

`ladder-11` applies it once already, to a blocker its own audit found before the review:
`claims` fails the value-corroboration gate and cannot be balanced within ten records
([limitations](longserve-ladder.md#known-limitations)). It is in `ladder.EXPERIMENTAL`: its
generator, tests and battery rows stay, the plans hold no `claims` or `claims_plain` wave, and
no score or contrast counts it.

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
| Pilot | 17 campaign variants at 8K and 32K, depth 50, plus 7 Spanish bases at 8K | 41 | 8K, 32K | 0.08 h | 0.12 h |
| Primary | 17 campaign variants × depths 5, 50, 95 at 32K, plus 7 Spanish bases at 32K depth 50 | 580 | 32K | 1.60 h | 2.40 h |
| Extension 8K (`ext-8k`) | 7 bases and their 7 `_plain` controls at 8K depth 50 | 140 | 8K | 0.17 h | 0.26 h |
| Extension 128K (`ext-128k`) | 7 bases at 128K depth 50 | 70 | 128K | 0.66 h | 0.99 h |
| **Evaluation total** | 79 cells × 10 seeds | **790** | | **2.42 h** | **3.63 h** |

The campaign variants are the 19 of `ladder.FAMILIES` without the experimental `claims` and
`claims_plain` (`ladder.CAMPAIGN_FAMILIES`).

- The seeds are 10 fresh seven-digit evaluation seeds and one pilot seed, drawn from
  `ladder-11/eval` and `ladder-11/pilot` and disjoint from each other. Pilot and evaluation
  background files are disjoint by digest. Pilot results never count toward evaluation.
- This campaign is **exploratory**, not statistical certification. A later
  [certification subset](longserve-ladder-evaluation.md#certification-subset) with at least
  30 disjoint seeds per cell and preregistered acceptance criteria on both `correct` and `grounded` is specified but not
  frozen. It would take 510 waves, about 1.4 h (2.1 h pessimistic).
- Explanations are scored deterministically, provisionally by an independent judge and
  definitively by a blinded human sample ([evaluation](longserve-ladder-evaluation.md)).
  Human effort per configuration is about 4.4 h per rater for two raters (7.3 h at
  10 min per item; the maximum the sampling rules allow is 11.6 h, or 19.3 h at 10 min). The judge needs its own
  inference approval.
- The order is shuffled with `ORDER_SEED`. Waves that share a background order (the same
  instance with different controls or languages) are more than 12 waves apart. This
  reduces prefix-cache carry-over in cold waves.
- The estimate is serial. Each wave costs the sweep's median TTFT (8K 1.8 s, 32K 7.4 s,
  128K 31.1 s), plus output at 200 token/s (40–55 tokens, or 220 with an explanation)
  and a 2 s allowance for rendering and server checks. LS-02 measured 0.06 s between
  waves, so the allowance is conservative. The 5 s sampler padding applies before and
  after each run, not each wave, as in LS-02. The total counts three evaluation runs,
  one per block. 32K waves take 66% of
  the time and 128K waves 27%.
- There are 52 preregistered contrasts, listed in the freeze record (none for `claims`):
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

- **VRAM.** During the sweep, VRAM used was 28,926,263,296 B (26.9 GiB) at rest and
  peaked at 30,448,824,320 B (28.36 GiB), out of 34,208,743,424 B (31.9 GiB). This plan
  stays at or below 128K. **Stop above 32,212,254,720 B (30.0 GiB)**, the same limit as
  LS-02.
- **Host memory and swap.** Use the LS-02 limits. **Stop if `MemAvailable` falls below
  2 GiB or the server's `VmSwap` rises above 0.** The 4 GiB swap stayed practically full
  during the sweep. The collector itself needs a few hundred MB.
- **Disk.** At the sweep's 37.6 KB per wave plus 8.5 MB per hour of host samples,
  expect about 50 MB for the evaluation (149 MB at three times that) and 2.2 MB for the pilot. Add 12.5 MB of corpus and
  any optional host samples. Reserve at least 1 GB.
- **Dedicated instance.** The runner needs an idle server with no other traffic. Never
  point it at the production endpoint. Since LS-02 `ls02-diagnostics-3`, `longserve run`
  refuses port 8086, the production endpoint, before it connects. A second instance does not fit in the
  remaining VRAM, so production must be stopped during each window. Do not change the
  power cap (250 W), memory, swap or services. Record them as found.
- **Windows.**
  1. Pilot and gate review: about 5 minutes of collection plus setup and review.
  2. Primary: about 1.6 h (2.4 h pessimistic).
  3. Extensions: `ext-8k` about 0.2 h (0.3 h pessimistic), then `ext-128k` about 0.66 h
     (1.0 h pessimistic). They are separate runs and can share one window.

  Each window also needs setup and `verify_longserve` time. Record the model and weight
  digests, tokenizer, template, engine version, context, cache slots and power cap with
  every run.

## Pilot gate

Proceed to evaluation only if all of the following hold, then ask the operator again:

- **Before the window, offline:** all 41 pilot and 790 evaluation waves prepare with the
  server's tokenizer files (`ladder render --tokenizer`, no server). Any 8K failure is listed
  and preregistered as skipped. A failure at 32K or 128K blocks the campaign.
- All 41 pilot waves prepare in the collector with the server tokenizer.
- No answer is truncated at the 512-token reserve.
- The receipt verifies.
- The operator or reviewer has read one prompt per family and language and found no
  ambiguity. There is no `ladder-12` in this phase: a problem found here excludes the affected
  variant or family under the campaign rule, never a silent edit.

The gate never uses accuracy.

## Stopping criteria

The runner stops by itself on interference, capacity changes, foreign receipts and
transport failures. The operator also stops between waves on any of the following:

- a preparation failure at 32K or 128K, `cache_mismatch` on a cold wave, or a truncated answer.
  An 8K wave that fails to prepare is recorded as unprepared and skipped, and never stops a block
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
3. Decided: 10 seeds per cell for this exploratory campaign. Approve or change the
   [certification subset](longserve-ladder-evaluation.md#certification-subset) before it is frozen.
4. Decided: hybrid explanation evaluation with a preregistered stratified human sample.
   Still open: the two raters, and the judge `model_id`, `model_version` and `model_family`,
   which must differ from the evaluated model.
5. `longcases._position` can reject a valid prompt when a REF's token bytes match at an
   unaligned offset ([details](longserve-ladder.md#rendering-and-offline-checks)). It fails
   safely, with a preparation error and never a wrong grade. Fixing it changes
   `longcases.py` and therefore the module set, so decide whether to include it in the
   integration PR.
6. Decide whether `ext-8k` is worth its time if many of its waves fail to prepare. Failures there are skipped and never stop `ext-128k`.
