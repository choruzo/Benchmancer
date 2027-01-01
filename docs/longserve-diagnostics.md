# LS-02: matched retrieval, abstention and multi-value diagnostics

[LongServe](longserve.md) · [Cases](longserve-cases.md) · [Metrics](longserve-report.md) · [Module](../benchmancer/longdiag.py) · [Frozen plan](../examples/ls02/)

This is a preregistered design for issue [#31](https://github.com/choruzo/Benchmancer/issues/31).
It adds matched case variants, a frozen pilot and evaluation plan, and an offline
analysis. **Nothing here has been collected.** A physical collection needs separate
operator approval, a dedicated instance and a maintenance window (see
[Resources and production impact](#resources-and-production-impact)). The
published results for the exploratory sweep belong to [#30](https://github.com/choruzo/Benchmancer/issues/30).

## Why: what the sweep actually shows

The exploratory sweep `sweep-2027-01-01` ran 125 cold single-session waves of
Qwen4 (engine `qwen4-native`, server 0.4.1, context 260,096, IQ3_XXS according to
the configuration) on an R9700 with a configured 250 W cap. Lookup passed 56/75,
absent 0/25 and multi4 13/25 on the strict score. The LS-01 audit for #30
compared every answer with the records in its own context using `scenario()`:

- Every failed lookup (19 waves: four at 50%, nine at 75% and six at 95%) returned the
  **staging** key of the same ticket. That record always sat at 8% of the window. No
  answer chose the `-B` record. No lookup or absent answer contained an invented value.
- absent at 5% and 25% (10 waves) returned the key of `T-XXXX-archive`, which
  occupies the requested depth. absent at 50–95% (14 waves) returned the same-ticket
  staging key at 8%. One wave (50%, 8K) abstained with `UNKNOWN` inside a Markdown
  fence. It failed strict grading but passed content grading.
- multi4 was correct in content for 24/25 waves. Eleven failed only because of a JSON
  fence and one contained a value that appears nowhere in the context.
- Facts depend on family, seed and depth, not on the window. The sweep had 15 lookup
  instances (three seeds), five absent instances (seed 201) and five multi4 instances
  (seed 301). Each was rendered at five windows. **The five windows are repeated
  measurements of one instance.** They are not independent samples.

In `scenario()`, the distractors of lookup and absent use the positions farthest from
the target. For targets at 50% or deeper, the same-ticket staging record therefore
lands at 8%, before the target. For 5% and 25% it lands at 92%, after the target.
The apparent **depth effect is confounded with the position of an exact-identifier
competitor**. Possible causes are primacy or choosing the first record with the exact
ticket. The sweep cannot separate target position, competitor position, identifier
similarity and length. This design does.

## Variants

All new families rewrite distractor records of an existing base family. They keep the
base **salt**. Source order, background files, record values, reference IDs, prompt
template, question, oracle and all remaining records are therefore identical.
Each answers a specific question. Lookup has no `_unrelated` variant because no
answer chose the `-B` record, so `lookup_nostaging` already removes the only
competitor that was chosen.

| Family | Change against its base | Question |
|---|---|---|
| `lookup` / `absent` | none (v1) | baseline. Target, `T-X / staging`, `T-X-B` (lookup) or `T-X-archive`, staging, `-B` (absent) |
| `lookup_distinct` / `absent_distinct` | v1. Distractor initial `T` → `X`/`Y`/`R` | one-character identifier change |
| `lookup_nostaging` | staging record renamed to an unrelated ticket `X-…` | does the exact-ID, wrong-environment competitor cause the misses? Target position without that competitor |
| `lookup_mirror` | each distractor moved from p to 100 − p | competitor before vs after the target at 25, 50 and 75% |
| `absent_nostaging` | staging renamed, `-archive` and `-B` kept | abstention against suffix near-matches only |
| `absent_unrelated` | all three distractors renamed to one unrelated ticket | **true absence**. No identifier resembles the question. |
| `absent_mirror` | as `lookup_mirror` | competitor side for abstention |

An unrelated identifier comes from `longcases.unrelated()`. It has the same length and
differs from the question's identifier at every position. It shares no pair of
adjacent characters with that identifier. Records keep their schema
(`registry / ID / environment / key=V…`), so they remain **semantic** distractors
without lexical overlap. For `_nostaging` and `_unrelated` the rendered byte length
is unchanged. `_mirror` changes only positions. At 50%, the competitor keeps its
distance of 42 points and changes sides. At 25% and 75%, its distance to the target
also falls from 67 to 17 points (see the [test](../tests/test_longdiag.py)).
Mirror variants are planned only at 25, 50 and 75%. At 5% and 95% a mirrored
distractor would stay on the same side.

### Control inventory

| Control requested | Where it is measured |
|---|---|
| exact vs partial identifier match | `lookup` vs `lookup_nostaging`, `absent` vs `absent_nostaging` |
| near-identical identifiers | `_distinct` (one character), `absent_nostaging` (`-archive`, `-B` suffixes) |
| lexical vs semantic distractors | `_unrelated` keeps the record schema with no shared identifier. `multi*` debug values share ticket and key |
| true absence, correct abstention | `absent_unrelated`, category `exact` on an `UNKNOWN` oracle |
| multiple scattered values | `multi2`, `multi4`, `multi8` at 50/75/95% and 32K, plus 128K at 75% |
| invented answers | category `fabricated`: a value found in no record |
| format or instruction errors | categories `format`, `wrong_keys`, `unparseable` |
| short context with the same facts | the same instance at 8K (and 16K) as at 32–128K |

## Matched comparisons and what still differs

Paired comparisons share seed, language, split, base family and, when both sides
fix them, window and depth. The case generator guarantees the same values, oracle,
reference IDs, source order and chat template. Generation settings come from the
collector (temperature 0, fixed reasoning effort) and do not vary.

A real tokenizer can still shift positions slightly. `X-9A3C…` may use a different
number of tokens from `T-4FA6…`, and the renderer compensates with background text.
Each request records `prompt_n`, the token index of every anchor and the source
counts in `cases.jsonl`. `longdiag.parity()` reports for every matched pair the
prompt length difference, the displacement of the target anchor, the largest
displacement of any unmoved record, whether the source lists are identical and the
oracle agreement. Offline with the byte tokenizer, all differences are zero. With the
pinned corpus, `longdiag render` prepares all 38 pilot and 1,090 evaluation waves.
Their 21 and 620 matched pairs show no length, anchor or oracle difference. The renderer already rejects any prompt outside 0.5%
of its target length and any anchor more than one point from its target.

These differences are unavoidable and are analysed as such:

- **Depth** enters the instance, so a depth comparison uses different values and
  backgrounds. Depth contrasts are **unpaired** (Wilson intervals and the Newcombe
  hybrid score interval for the difference).
- **lookup vs absent** and **multi2/4/8** have different salts. They are unpaired.
- **Windows** repeat the same instance. Length contrasts are **paired** across windows
  (exact McNemar test). Tallies are never pooled across windows. Pooling over depths
  is allowed because each depth is a distinct instance.

## Metrics and categories

`longdiag.classify()` assigns each planned request to exactly one category. It
recomputes the oracle from the case identity and rejects a recorded answer key that
disagrees.

| Category | Meaning |
|---|---|
| `exact` | strict pass. One JSON object, exact keys, string values equal to the oracle (exact retrieval or correct abstention) |
| `format` | correct content but fenced or with non-string scalars. This is a **format error**, reported apart from content errors |
| `distractor` | a value taken from another record (field label, e.g. `distractor:staging`, `distractor:debug:K1`) |
| `false_positive` | a value where the oracle is `UNKNOWN` (label names the record, e.g. `false_positive:archive_renamed`) |
| `false_abstention` | `UNKNOWN` where a value exists |
| `fabricated` | a value that appears in no record |
| `wrong_keys`, `unparseable` | instruction-following failures without a usable object |
| `truncated`, `invalid`, `cache_mismatch` | submitted but not a valid response |
| `unsent` | planned but never written to the server |

Per cell the analysis reports planned, unsent and submitted counts, exact retrieval
(strict) and content accuracy with Wilson 95% intervals, the number of format-only
errors, false positives, fabricated answers, truncations and invalid responses, the
mean field F1 from the recorded score and all field labels. Invalid and truncated
responses count as failures and unsent waves are excluded, as in the
[depth table](longserve-report.md#denominators). Paired contrasts report the 2×2
table, both rates with Wilson intervals, the difference and the exact McNemar p-value
(`configs.mcnemar`). Each instance is attempted once, so a pair is one instance.
The ordinary LongServe report still lists `lookup` in its depth table. With 10 seeds
per cell it marks every cell as insufficient, as intended.

## Frozen plan

Generated by `python3 -m benchmancer.longdiag plan --out examples/ls02` and checked by
`python3 -m benchmancer.longdiag check examples/ls02` and the test suite.

| File | SHA-256 |
|---|---|
| [`ls02-eval.json`](../examples/ls02/ls02-eval.json) | `2dd842f832259e5a13e35b7293d8306816e6f963d5c0e99ff8ced55d26fc640b` |
| [`ls02-pilot.json`](../examples/ls02/ls02-pilot.json) | `e334426b97200e0f046d35cd9e905e0b25410acbfcb05e9609c7bddc537e8740` |

[`ls02-freeze.json`](../examples/ls02/ls02-freeze.json) records the protocol ID
`ls02-diagnostics-1`, the corpus digest, the SHA-256 of every `long*.py` module at
freeze time, the seeds, order seed and spacing, all cells, the preregistered
contrasts and, per plan, the file digest, `report_plan_sha256` (the value the
LongServe report and receipt will show: eval
`6e6762d4245ce000f2ef2daa3d8a780540dcb2e47450c97a41cdaffb91aaaa29`, pilot
`23b4d9651990fc41ccb502d17213444094ba7963a7e3bc765a864f421b3f702e`) and
`cases_sha256`, a digest of every planned case identity, record and answer key.
Compare the `modules` of a run manifest with the freeze record before collection.

**Seeds, repeats and windows.** Each cell has 10 distinct seven-digit seeds, the same
10 in every evaluation cell, so that variants and windows can be paired. Each
(family, seed, depth) is one instance. Windows re-render it and are repeated measures.
No wave is repeated (`repeats_per_seed` = 1). The pilot uses a disjoint seed and the
`pilot` split, whose background files are disjoint from evaluation files.
The sweep used seeds such as 201 and 301. Before collection, confirm that none of
the evaluation seeds (in the freeze record) appeared in the sweep plan.

**Order.** The evaluation plan runs all `primary` waves, then all `extension` waves.
Each block is shuffled by `random.Random(3120270101)` (`ORDER_SEED`).
Waves that share a salt (same source order and values) are at least 12 positions apart,
so a retained prompt cache is unlikely to turn a cold wave into a hit. Wave IDs
carry the execution index, family, window, depth and seed.

### Cells (10 seeds each)

Depths in bold are in the primary block. The rest are in the extension block.

| Family | 8K | 16K | 32K | 64K | 128K |
|---|---|---|---|---|---|
| `lookup` | 50 **75** 95 | 50 **75** 95 | **5 25 50 75 95** | 50 **75** 95 | 5 25 50 **75** 95 |
| `lookup_distinct` | | | **5 25 50 75 95** | | 50 75 95 |
| `lookup_nostaging` | **75** 95 | **75** 95 | **5 25 50 75 95** | **75** 95 | 50 **75** 95 |
| `lookup_mirror` | | | **25 50 75** | | 50 75 |
| `absent` | **75** 95 | **75** 95 | **5 25 50 75 95** | **75** 95 | 5 25 50 **75** 95 |
| `absent_distinct` | | | **5 25 50 75 95** | | 50 75 95 |
| `absent_nostaging` | | | **5 25 50 75 95** | | 50 75 95 |
| `absent_unrelated` | **75** 95 | **75** 95 | **5 25 50 75 95** | **75** 95 | 50 **75** 95 |
| `absent_mirror` | | | **25 50 75** | | 50 75 |
| `multi2`, `multi4`, `multi8` | | | **50 75 95** | | 75 |

This gives 109 cells: 66 primary and 43 extension. Early depths (5 and 25%) stay
as controls at 32K and for lookup and absent at 128K. Depths 50–95% carry most cells.
All windows keep the default 512-token output reserve. 256K is excluded.

### Preregistered contrasts

All 36 contrasts are listed in the freeze record and computed by `analyze`. They are
exploratory, with no multiplicity correction, and they generate hypotheses.

| Question | Contrast | Type |
|---|---|---|
| 1. inability to abstain | `absent_unrelated` per cell and pooled over depths | rates |
| 2. exact-ID wrong-environment competitor | `lookup` vs `lookup_nostaging`, `absent` vs `absent_nostaging` (32K and 128K at 50–95%, and 32K at 5–25% for lookup) | paired |
| 2. suffix near-match (`-archive`, `-B`) | `absent_nostaging` vs `absent_unrelated` | paired |
| 2. one-character change | `lookup`/`absent` vs `_distinct` | paired |
| 3. target position without a competitor | `lookup_nostaging` 5–25% vs 75–95% at 32K (and `lookup`) | unpaired |
| 3. competitor side (primacy) | `lookup`/`absent` vs `_mirror` at 25–75% (32K) and 50–75% (128K) | paired |
| 4. effective length | 8K vs 16K, 32K, 64K and 128K at 75% for `lookup`, `lookup_nostaging`, `absent`, `absent_unrelated` | paired (same instance) |
| 5. multiple values | `multi2` vs `multi8` at 50–95%, 32K. Per-cell exact, content, F1 and field labels for 2/4/8 | unpaired |

Reading guide. If `lookup_nostaging` passes at 50–95% while `lookup` fails, the sweep's
depth pattern came from the competitor. If `lookup_mirror` also recovers at 50–75%,
the model prefers the first exact-ticket record. If `absent_unrelated` abstains but
`absent_nostaging` does not, suffix near-matches drive the false positives. If
`absent_unrelated` also fails, the model cannot abstain. With 10 instances per cell the
Wilson half-width is up to about ±0.3. Pooled over three depths (30 pairs) it is about
±0.17. These are screens, not estimates for deployment.

## Pilot

[`ls02-pilot.json`](../examples/ls02/ls02-pilot.json) has 38 waves in a fixed order,
smallest windows first. It contains all 12 families at 75% for 8K, 32K and 128K, and
two cache probes. The probes immediately repeat the 32K lookup and then render its
`_nostaging` sibling with `cache: observe`. Pilot answers are not used for
evaluation and cannot change the evaluation plan. The pilot checks feasibility and
the following gates:

1. every wave renders and is submitted (no `preparation_failed` or `context_limit`)
2. `analyze` on the pilot reports no oracle mismatch. Record the largest prompt and
   target-anchor differences between matched variants
3. every cold wave has `cache_n = 0`. If the repeat probe hits the cache, the server
   retains prompts across requests. Then either disable retention on the dedicated
   instance or confirm that the 12-wave spacing exceeds the number of retained prompts
4. no truncation at the 512-token reserve, including `multi8`
5. median TTFT within 1.5× of the assumptions below. Otherwise re-estimate the
   duration. The plan does not change.
6. resource limits below hold throughout

A gate that fails stops the campaign. Any change to cells, seeds, reserve or order
requires a new protocol ID and a new freeze, never an edit of these files.

## Resources and production impact

| | Pilot | Primary | Extension | Evaluation total |
|---|---|---|---|---|
| Requests (1 session per wave) | 38 | 660 | 430 | 1,090 |
| Estimated duration | 0.21 h | 2.91 h | 3.55 h | 6.46 h (9.69 h at ×1.5) |

The estimate is serial: median TTFT from the sweep (8K 1.8 s, 32K 7.4 s, 128K 31.1 s;
16K and 64K at the measured 4,300 token/s prefill), output at 200 token/s (16 tokens,
or 30/56/110 for multi2/4/8), 5 s padding between waves and a 2 s allowance for
rendering and server checks. 128K waves take 53% of the evaluation time.
`longdiag.estimate()` reproduces it and the freeze record stores it by window.

- **VRAM.** The sweep used about 28.9 of 32 GB with the same server configuration and
  windows up to 128K. This plan does not exceed 128K, so the expected peak is the sweep
  peak with about 3 GB of headroom. Stop above 31 GB.
- **Host memory.** The collector holds the corpus and one token array per section used,
  an estimated few hundred MB at most. The risk is the server's host memory with
  10–11 GB available and the 4 GB swap nearly full. Start only with swap activity under
  control. Stop if available memory falls below 2 GB or swap use grows by more than
  256 MiB during the run.
- **Disk.** The sweep wrote about 4.7 MB for 125 waves (37.6 KB per wave). Expect about
  40 MB for the evaluation (120 MB at three times that rate) and 1.4 MB for the pilot,
  plus 12.5 MB of corpus and the optional host samples. Reserve at least 1 GB.
- **Dedicated instance.** The runner requires an idle server with no other traffic and
  stops on unaccounted requests. Never point it at the production endpoint
  (`127.0.0.1:8086`). A second instance of this size does not fit in the remaining VRAM,
  so production must be stopped for the window. Plan three windows: pilot and gate
  review (about 30 minutes), primary (about 3 h, 4.4 h pessimistic), extension
  (about 3.6 h, 5.3 h pessimistic), each with setup and verification time.
- **Record with every run.** Model and weight file digest, quantisation, tokenizer and
  chat template, engine kind and version, actual context (`health.max_context`), cache
  settings and slots, and the power cap. The manifest records the engine block and, with
  `--bdf`, `sensors.power_cap_uw`. Check that it reads 250,000,000 µW. With `--no-probe`
  record the cap separately.

### Stopping criteria

The runner stops by itself on interference, capacity changes, foreign receipts,
contaminated history and transport failures. The operator also stops between waves on:

- any preparation failure, `cache_mismatch` on a cold wave, or truncation of a
  single-value answer
- VRAM, memory or swap beyond the limits above, a power cap other than 250 W, or GPU
  temperature beyond the operator's limit
- three consecutive waves with TTFT above twice the planned median for their window
- elapsed time above 1.5 times the session estimate, or the end of the maintenance window

Never stop or extend because of observed accuracy. To resume, keep the partial run and
start a new run directory with the remaining waves of the frozen plan:

```sh
"$py" -I -m benchmancer.longdiag tail --plan "$bench/examples/ls02/ls02-eval.json" \
  --block primary "$work/ls02-e1" --out "$work/ls02-e2-plan.json"
```

`tail` keeps the frozen order and IDs. `analyze` accepts several run directories in
order. It uses the first submitted attempt of each wave, reports later attempts as
`repeats_ignored` and rejects waves that are not in the frozen plan.

## Procedure (not executed)

Use the [installation](longserve.md#install-and-check-offline) and
[collection](longserve.md#collect-on-a-dedicated-instance) instructions with this
checkout, a dedicated `url`, and the plan paths below. Verify every closed run with
`verify_longserve` before analysis.

```sh
"$py" -I -m benchmancer.longdiag check "$bench/examples/ls02"
"$py" -I -m benchmancer.longdiag render --corpus "$work/sources.json" \
  --plan "$bench/examples/ls02/ls02-pilot.json"       # byte tokenizer, offline
"$py" -I -m benchmancer.longserve run --url "$url" --model "$model" --profile "$profile" \
  --corpus "$work/sources.json" --plan "$bench/examples/ls02/ls02-pilot.json" \
  --bdf "$bdf" --server-pid "$pid" --out "$work/ls02-p1"
"$py" -I -m benchmancer.longdiag analyze --plan "$bench/examples/ls02/ls02-pilot.json" \
  "$work/ls02-p1" --out "$work/ls02-pilot-analysis.json"
```

## Certification (later, separate)

This exploratory plan cannot certify a cell. A later certification needs its own
frozen plan with at least 30 fresh distinct seeds per certified cell, one attempt per
seed and no invalid or unsent waves. It uses the existing gate: Wilson 95% lower bound
of at least 0.8 on exact retrieval ([denominators](longserve-report.md#denominators)).
For abstention cells, apply the same bound to correct abstention and report the upper
bound of the false-positive rate. Choose the cells before collection. Exploratory
results never count toward it.

## Compatibility

- The case protocol stays `longserve-1`. `VERSION` is part of the corpus digest and
  every salt, so changing it would change every case. The 15 existing families produce
  byte-identical records, answer keys, identities, salts and byte-tokenizer renders.
  [`test_longcases_compat.py`](../tests/test_longcases_compat.py) checks this against a
  snapshot generated by the unchanged 0.2.0 generator.
- `verify_longserve` compares `manifest["modules"]` with the installed `long*.py`
  files. This change edits `longcases.py` and adds `longdiag.py`. **Runs recorded with
  0.2.0, including the sweep, must be verified with the 0.2.0 release** (tag `v0.2.0`
  or its wheel). Newer code reports `mismatched modules` for them by design. Never
  rewrite their manifests.
- LS-02 runs must be collected and verified with a checkout whose module digests equal
  `modules` in the freeze record.
- Results in `results/` and the M11–M13 identifiers are unchanged.

## Limitations

- Only English is planned. Spanish adds a translation factor and doubles the time.
- Renamed records keep the registry schema. No variant removes every registry record,
  because an anchor is needed at the requested depth.
- A mirrored competitor at 25% or 75% also changes its distance to the target.
  Only 50% is a pure change of side.
- Each instance is attempted once at temperature 0. The pilot repeat is the only check
  of determinism.
