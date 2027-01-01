# LS-02: matched retrieval, abstention and multi-value diagnostics

[LongServe](longserve.md) · [Cases](longserve-cases.md) · [Metrics](longserve-report.md) · [Plan generator](../benchmancer/longdiag.py) · [Analysis](../benchmancer/ls02_analysis.py) · [Frozen plan](../examples/ls02/)

This is a preregistered design for issue [#31](https://github.com/choruzo/Benchmancer/issues/31).
Protocol **`ls02-diagnostics-3`** replaces `ls02-diagnostics-1` and `-2` after two
independent reviews. None of these versions has been collected. A physical
collection needs separate operator approval and a dedicated instance. It runs in
approved maintenance windows (see [Resources and requirements](#resources-and-requirements)).
The published results for the exploratory sweep belong to [#30](https://github.com/choruzo/Benchmancer/issues/30).

## Why: what the sweep actually shows

The exploratory sweep `sweep-2027-01-01` ran 125 cold single-session waves. The
manifest records model `qwen4`, engine `qwen4-native` 0.4.1 and a context of
260,096 tokens. The configuration uses IQ3_XXS. It ran on an R9700 whose
`power1_cap` read 250,000,000 µW. On the strict score, lookup passed 56/75,
absent 0/25 and multi4 13/25. The LS-01 audit for #30 compared every answer with
the records in its own context using `scenario()`:

- **Lookup.** All 19 failed lookups (four at 50%, nine at 75% and six at 95%) returned
  the **staging** key of the same ticket. That record always sat at 8%. No answer chose
  the `-B` record. No lookup or absent answer contained an invented value.
- **Absent.** At 5% and 25% (10 waves), absent returned the key of `T-XXXX-archive`, which
  occupies the requested depth. At 50–95% (14 waves) it returned the same-ticket staging
  key at 8%. One wave (50%, 8K) abstained with `UNKNOWN` inside a Markdown fence. It
  failed strict grading and passed content grading.
- **multi4.** 24/25 waves were correct in content. Eleven failed only because of a JSON fence.
  The remaining wave (`w056-multi4-64k-d75-s301`) returned all four correct values
  without their `V` prefix. The #30 audit labels it `prefix_dropped`.
- **Instances.** Facts depend on family, seed and depth, not on the window. The sweep had 15
  lookup instances (three seeds), five absent instances (seed 201) and five multi4
  instances (seed 301), each rendered at five windows. **Windows are repeated
  measurements of one instance**, not independent samples.

In `scenario()`, lookup and absent distractors take the positions farthest from the
target. For targets at 50% or deeper, the same-ticket staging record lands at 8%,
before the target. For 5% and 25% it lands at 92%, after the target. The apparent
**depth effect is confounded with the side and distance of an exact-identifier
competitor** (primacy, or picking the first record with the exact ticket). The sweep
cannot separate target position, competitor position, identifier similarity and
length. This design separates them.

## Variants

Every new family rewrites records of an existing base family and keeps its **salt**.
Source order, background files, record values, reference IDs, prompt template,
question and oracle are therefore identical to the base. Unless stated, the target
record is unchanged.

| Family | Change against its base | Isolates |
|---|---|---|
| `lookup`, `absent` | none (v1). lookup: target, `T-X / staging`, `T-X-B`. absent: `T-X-archive` at the depth, staging, `-B` | baseline |
| `lookup_distinct`, `absent_distinct` | v1. Distractor initial `T` → `X`/`Y`/`R` | one-character identifier change |
| `lookup_nostaging`, `absent_nostaging` | staging renamed to an unrelated ticket | exact-ID, wrong-environment competitor |
| `lookup_unrelated`, `absent_unrelated` | every distractor renamed to one unrelated ticket | no similar identifier. The renamed records still hold keys at the v1 positions |
| `lookup_keyless` | as `lookup_unrelated`, and every distractor becomes `audit / … / retired / no key recorded` | target position and length with **no competing key anywhere** |
| `absent_keyless` | as `absent_unrelated`, and the record at the depth becomes `audit / R-… / retired / no key recorded` | abstention without a keyed record at the depth |
| `lookup_before`, `lookup_after`, `absent_before`, `absent_after` | staging placed exactly 20 points before or after the depth. `-B` renamed | competitor side at a fixed distance |
| `lookup_alias` | target environment `production` → `live` | semantically compatible alias without lexical overlap |
| `lookup_lexical` | staging environment `staging` → `products` | lexical overlap without semantic relation |

An unrelated identifier (`longcases.unrelated()`) has the same length and differs from
the question's identifier at every position. It shares no pair of adjacent characters
with it. Renamed records keep their schema, so they remain **semantic** distractors
without lexical overlap. `_nostaging` and `_unrelated` keep the rendered byte length.
`_alias`, `_lexical` and `_keyless` change a few characters. `_keyless` finds the
record line by its content, not by its line number. `_before` and `_after`
change only positions. They exist at 25, 50 and 75%, where `depth ± 20` stays inside
the window.

The first draft's `_mirror` variants (p → 100 − p) remain in the case generator but are
**not planned**. They put the competitor after the target at 25% and before it at
50–75%. They also changed its distance from 67 to 17 points. Pooling them would cancel
a primacy effect. `longdiag.competitor_side()` reports the side of the exact-ticket
competitor per family and depth. The [tests](../tests/test_longdiag.py) reject any
paired contrast whose pooled depths change that orientation. `longdiag.keyed_sides()`
goes further and lists the side of **every** keyed non-target record. It detects
records by their `key=` field only; the `K0=` and `free=` fields of the multi and join
families are not covered. In
`lookup_unrelated`, for example, the renamed staging and `-B` keys lie after the target
at 5 and 25% and before it at 75 and 95%. The primary position and length contrasts
therefore use `lookup_keyless`, where that list is empty at every depth, and a test
enforces it. Every contrast records `keyed_sides_vary` for the depths it touches.

### Control inventory

| Control | Where it is measured |
|---|---|
| exact ticket, wrong environment | `lookup` vs `lookup_nostaging`, `absent` vs `absent_nostaging` |
| partial identifier match | `lookup_nostaging` (keeps `T-X-B`) vs `lookup_unrelated` |
| near-identical identifiers | `_distinct` (one character), `absent_nostaging` (`-archive`, `-B` suffixes) |
| semantic distractor, no lexical overlap | staging vs production. Renamed `_unrelated` records keep the schema |
| lexical distractor, no semantic relation | `lookup_lexical` (`products`) |
| semantic alias of the target | `lookup_alias` (`live`) |
| true absence and correct abstention | `absent_unrelated`, `absent_keyless` (category `exact` on an `UNKNOWN` oracle) |
| competitor side and distance | `_before` vs `_after` at ±20 points. 50% (30 vs 70) is the principal reading |
| no competing key | `lookup_keyless` |
| multiple scattered values | `multi2`, `multi4`, `multi8`, with field accuracy by record position |
| calculation | `join` at 32K, 50/75/95%. Category `calculation` for a wrong `free` value |
| invented answers | category `fabricated`: a value found in no record |
| format and instruction errors | `format`, `value_format`, `wrong_keys`, `unparseable` |
| short context with the same facts | the same instance at 8K and 16K as at 32–128K |

## Matched comparisons and tokenization

Paired comparisons share seed, language, split, block and base family. When both sides
fix them, they also share window and depth. The generator guarantees identical values,
oracle, reference IDs and source order. Generation settings (temperature 0, fixed
effort) come from the collector and do not vary.

A real tokenizer can still shift positions slightly. The renderer compensates with
background text. Every request records `prompt_n`, the token index of every anchor and
the source counts. `ls02_analysis.parity()` reports for each matched pair the prompt
length difference, the target-anchor displacement, the largest displacement of any
unmoved record, source identity and oracle agreement.

**Preregistered parity limits** (`PARITY` in the freeze record), per matched pair at one
window with input target T = window − reserve:

- |Δ`prompt_n`| ≤ 0.25% of T
- target-anchor displacement ≤ max(16 tokens, 0.1% of T)

A pair outside either limit is excluded from every paired contrast. Each contrast also
reports `sensitivity_all_pairs` with all pairs, and sets `parity_flag` when more than
10% of its pairs are excluded. Length contrasts compare windows, so they skip these
limits. With the pinned corpus and the byte tokenizer, all 62 pilot and 1,320
evaluation waves render. The 42 and 860 matched pairs show no length or anchor
difference, and none exceeds a limit.

Unavoidable differences are analysed as such:

- **Depth** enters the instance. A depth comparison uses different values and
  backgrounds, so it is **unpaired**: Wilson intervals, the Newcombe hybrid score
  interval and the two-sided Fisher exact test.
- **lookup vs absent** and **multi2/4/8** have different salts. They are unpaired.
- **Windows** re-render the same instance. Length contrasts are **paired**. Tallies are
  never pooled across windows. Pooling over depths is allowed, because each depth is a
  distinct instance.

## Outcome categories and interpretation

`ls02_analysis.classify()` assigns each planned request to exactly one category. It
recomputes the oracle from the case identity and rejects a recorded answer key that
disagrees. When a request has several field errors, the first of the following takes
precedence: `fabricated`, `false_positive`, `distractor`, `calculation`,
`false_abstention`, `value_format`.

| Category | Meaning |
|---|---|
| `exact` | strict pass: one JSON object, exact keys, string values equal to the oracle |
| `format` | correct values, but fenced or as non-string scalars |
| `value_format` | a value equal to the oracle except for a dropped `V` prefix, letter case or spaces (`prefix_dropped`) |
| `distractor` | a value from another record, labelled by role, e.g. `distractor:staging`, `distractor:debug:K1` |
| `false_positive` | any value where the oracle is `UNKNOWN`, labelled by the record it came from |
| `false_abstention` | `UNKNOWN` where a value exists |
| `calculation` | join `free` numeric but wrong: `total_only`, `reserved_only`, `other_cluster`, `added`, `reversed` or `arithmetic` |
| `fabricated` | a value that appears in no record |
| `wrong_keys`, `unparseable` | instruction failures without a usable object |
| `truncated`, `invalid`, `cache_mismatch` | submitted but not a valid response |
| `unsent` | planned but never written to the server |

Three rates are reported. *Exact* counts `exact`. *Content* counts `exact` and `format`.
*Lenient* adds `value_format`. Retrieval contrasts use content, because the
formatting errors have their own categories. **Abstention contrasts use lenient**, so
`{"key":"unknown"}` counts as correct abstention with a formatting error, consistent
with the table below. This applies to every contrast on an absent family. Invalid and truncated responses count as
failures. Unsent waves are excluded and listed separately.

**Preregistered reading of false-positive labels** (absent families):

| Label | Interpretation |
|---|---|
| `false_positive:staging` | exact ticket, wrong environment. The environment was ignored |
| `false_positive:archive`, `:B` | partial identifier match (suffix near-match) |
| `false_positive:*_renamed` | no lexical similarity. Attraction to the record schema or position. Counts as failure to abstain |
| `fabricated` | invention. Counts as failure to abstain |
| `format`, `value_format` with `UNKNOWN` | correct abstention with a formatting error |

In `absent_keyless` the only keys belong to the renamed staging and `-B` records. Its
comparison with `absent_unrelated` shows whether false positives there come from the
keyed record at the requested depth.

`lookup_alias` assumes that `live` denotes the production environment. This is an
interpretation and the collection cannot verify it. A miss there may reflect that
assumption. It does not necessarily show a retrieval failure.

For multi-value and join cases, `field_exact_by_position` counts correct fields by the
requested position of their record. The record at the requested depth (`K0`) has the
same position in multi2, multi4 and multi8. The contrast `values_at_target` compares
it directly, separately from the scatter of additional values.

## Frozen plan

`python3 -m benchmancer.longdiag plan --out examples/ls02` generates the files.
`python3 -m benchmancer.longdiag check examples/ls02` and the test suite check them.

| File | SHA-256 |
|---|---|
| [`ls02-eval.json`](../examples/ls02/ls02-eval.json) | `e8660018999ebe22066f0b476e224d51167a853242c23a90492b8f929cd20b4d` |
| [`ls02-pilot.json`](../examples/ls02/ls02-pilot.json) | `5458edfaa3f9d45fd04352541495590eac2c7c8ff7d4a5c3cef69c14d2d9c7cd` |

[`ls02-freeze.json`](../examples/ls02/ls02-freeze.json) records:

- the protocol ID, the corpus digest and the SHA-256 of every `long*.py` module
- the seeds, the order seed, the spacing and all cells
- the contrasts with their tier, the parity limits and `expected_run`
- per plan, the file digest, `cases_sha256` (every planned identity, record and oracle)
  and `report_plan_sha256`, the value the LongServe report and receipt will show:
  eval `ac316e1b11a334900759593c3bbaaf72376689c72d345342b41e28295290c35a`, pilot
  `07a20a4be17bad32530dd33d95a635b1623b49b02a91ec0c67a335df3b1ca5c9`

The freeze record changes whenever a collector module changes. Record its digest from
the checkout used for collection.

**Run identity (`expected_run`).** `analyze --freeze` rejects any run unless all of
these match:

- `version`, `corpus_sha256` and `modules`
- `request`: model `qwen4`, temperature 0, `reasoning_effort` `none`, no loop guard
- `health`: model, `max_context` 260,096, version 0.4.1
- `engine`: `qwen4` / `qwen4-native` / `Qwen4` with context 260,096
- `sensors.power_cap_uw` 250,000,000

Each run directory must also contain `ls02-instance.json`, written by the operator.
It holds `weights_sha256`, `quantization` (`IQ3_XXS`), `tokenizer_sha256` and
`chat_template_sha256`. Fields without a preset value must be nonblank and equal
across all combined runs. So must `profile`, the full `engine` and `health` blocks,
`rendered_suffix_ids` and `serving`. A different model, quantization or context needs
a new protocol and freeze.

**Seeds, repeats and windows.** The evaluation has two self-contained blocks, `core`
and `length`. Each block has its own 10 distinct seven-digit seeds, and every cell of
a block uses all 10. A (family, seed, depth) triple is one instance. Windows re-render
it. No wave is repeated (`repeats_per_seed` = 1). Both sides of every paired contrast
are in one block, so an interrupted window never splits a pair. The pilot uses three
other seeds and the `pilot` split, whose background files are disjoint from evaluation
files. The sweep used small seeds such as 201 and 301. Before collection, confirm that
the sweep plan used none of the seeds listed in the freeze record.

**Order.** `core` runs first, then `length`. `random.Random(3120270101)` (`ORDER_SEED`)
shuffles each block. Waves sharing a salt, and therefore source order and values, are
at least 12 positions apart. A retained prompt cache is therefore unlikely to turn a
cold wave into a hit. Wave IDs carry the execution index, family, window, depth and seed.

### Cells (10 seeds each)

`core` (800 waves, all at 32K)

| Families | Depths |
|---|---|
| `lookup`, `lookup_distinct`, `lookup_nostaging`, `lookup_unrelated`, `lookup_keyless` | 5 25 50 75 95 |
| `absent`, `absent_distinct`, `absent_nostaging`, `absent_unrelated`, `absent_keyless` | 5 25 50 75 95 |
| `lookup_before`, `lookup_after`, `absent_before`, `absent_after` | 25 50 75 |
| `lookup_alias`, `lookup_lexical`, `multi2`, `multi4`, `multi8`, `join` | 50 75 95 |

`length` (520 waves, other seeds)

| Families | Windows | Depths |
|---|---|---|
| `lookup_keyless` | 8K 16K 32K 64K 128K | 50 75 95 |
| `lookup`, `lookup_unrelated`, `absent_keyless` | 8K 32K 128K | 50 75 95 |
| `absent`, `absent_unrelated` | 128K | 50 75 95 |
| `lookup_before`, `lookup_after` | 128K | 50 75 |

The design has 132 cells: 80 in `core` and 52 in `length`. Early depths (5 and 25%) stay
as controls. Depths 50–95% carry most cells. All windows keep the 512-token output
reserve. 256K is excluded.

### Contrasts and statistics

There is one **primary** contrast per mechanism. The six primary p-values use Holm's
adjustment. The 36 secondary contrasts use Benjamini–Hochberg. A contrast without data
still counts as p = 1 in the size of its family. All are exploratory screens. None
certifies a cell.

| Mechanism | Primary contrast | Test |
|---|---|---|
| 1. inability to abstain | `absent_keyless`, 32K, all depths (50 instances): lenient abstention below 0.8 | one-sided exact binomial |
| 2a. exact ticket, wrong environment | `exact_id_wrong_env/lookup/32k`: `lookup` vs `lookup_nostaging`, 50–95% (30 pairs) | exact McNemar, Newcombe method 10 |
| 2b. partial identifier match | `partial_id_competitor/lookup/32k`: `lookup_nostaging` vs `lookup_unrelated`, 50–95% (30 pairs) | exact McNemar, Newcombe method 10 |
| 3. target position | `lookup_keyless` 5–25% vs 75–95%, 32K (20 vs 20) | Fisher, Newcombe hybrid |
| 4. effective length | `lookup_keyless` 8K vs 128K, 50–95% (30 pairs, same instances) | exact McNemar, Newcombe method 10 |
| 5. multiple values | `multi2` vs `multi8`, 32K, 50–95% (30 vs 30) | Fisher, Newcombe hybrid |

Mechanism 2 has two primaries. The #30 audit traced every lookup miss to the
exact-ticket staging record, so 2a tests the failure that was observed. Question 2 of
the operator's brief asks about partial identifier matches, and 2b tests that. The
two hypotheses differ and neither implies the other. 2b removes only the `T-X-B`
suffix match, keeping everything else fixed. Its pairs pool both sides of the `-B`
record: at 50% it lies after the target, at 75% and 95% before it
(`keyed_sides("lookup_nostaging", depth)`). Read 2b together with its per-depth
results and the per-depth sizes in `cells`, not as a single position-free effect. Mechanisms 3 and 4 use `lookup_keyless`,
the only family with no competing key at any depth. `lookup_unrelated` still has keys
that cross the target with the depth, so it is a secondary comparison
(`target_depth/lookup_unrelated/32k`, `renamed_keys/lookup/32k`).

**Competitor side.** This is measured before vs after at ±20 points, per depth and
never pooled. At 50% (competitor at 30 vs 70) the two positions are symmetric. It is the
**principal reading** (`reading: principal`). At 25% (5 vs 45) and 75% (55 vs 95), one
position touches a window edge. These are reported as `edge` readings. `analyze` adds a
`heterogeneity` entry per group. It lists the per-depth differences with their intervals
and whether those intervals overlap. The same applies at 128K for 50% and 75%.

The remaining secondary contrasts cover:

- the other identifier variants at 32K and 128K
- the keyed anchor, and the alias and lexical controls
- target depth with competitors
- the other length arms, all sharing their family's 8K arm and therefore not independent
- multi2 vs multi4, multi4 vs multi8, and `values_at_target`

`keyed_sides_vary` marks every contrast whose families place a keyed distractor on
different sides across the depths it touches. Each paired result includes:

- the 2×2 table
- both rates with Wilson intervals
- the difference with Newcombe's method-10 interval
- the exact McNemar p-value
- the parity exclusions with the all-pairs sensitivity

**Power.** If all n discordant pairs favour one side, the smallest exact McNemar p-value
is 2^(1−n): 0.031 for 6 pairs, 0.0078 for 8 and 0.0020 for 10. Holm tests the smallest
of six primary p-values at 0.05/6 ≈ 0.0083. A paired primary contrast therefore needs at
least 8 one-sided discordant pairs. With 30 pairs this is possible. A 10-pair contrast
cannot pass any correction over many tests. This is why no primary uses 10 pairs, and
why the 10-pair side readings are descriptive.

| Primary test | Required result at the first Holm step, 0.0083 (last step, 0.05) |
|---|---|
| mechanism 1 (n = 50, p₀ = 0.8) | at most 32/50 abstentions (34/50) |
| mechanisms 3 and 5 | 20/20 vs at most 13/20 (15/20), or 30/30 vs at most 22/30 (24/30) |

## Pilot

[`ls02-pilot.json`](../examples/ls02/ls02-pilot.json) has 62 waves. It runs all 20
planned families at 75% at 8K, 32K and 128K, one seed per window. Siblings that share a
salt are at least 4 positions apart. Two observed cache probes close the pilot:

- an immediate repeat of the last cold wave
- a repeat of the first cold wave, which measures how long prompts are kept

Pilot answers are not analysed for quality. They do not change the evaluation plan.
Gates:

1. Every wave renders and is submitted, with no `preparation_failed` or `context_limit`.
2. `analyze --freeze` reports no oracle mismatch and no matched pair outside the parity
   limits. Any exceedance stops the campaign for review.
3. Every cold wave has `cache_n = 0`. If a probe hits the cache, report the observed
   retention. The operator then decides on a requirement: disabling retention on the
   dedicated instance, or confirming that the 12-wave spacing exceeds it.
4. There is no truncation at the 512-token reserve, including `multi8`.
5. Median wave time is within 1.5× of the calibration below. Otherwise re-estimate the
   duration. The plan does not change.
6. The resource limits below hold throughout.

If a gate fails, the campaign stops. Any change to cells, seeds, reserve or order needs
a new protocol ID and a new freeze. Never edit these files.

## Resources and requirements

| | Waves (= requests) | Estimate | ×1.5 |
|---|---|---|---|
| Pilot | 62 | 0.25 h | 0.37 h |
| `core` | 800 | 1.69 h | 2.53 h |
| `length` | 520 | 2.39 h | 3.58 h |
| Evaluation total | 1,320 | 4.07 h | 6.11 h |

These are the rounded values stored in the freeze record. The ×1.5 column is computed
before rounding.

The estimate uses the sweep's **measured** median wall time of a single-session wave:

| Window | 8K | 16K | 32K | 64K | 128K |
|---|---|---|---|---|---|
| Median wave time (s) | 1.90 | 3.74 | 7.48 | 15.17 | 31.19 |

On top of that it adds:

- the measured mean gap of 0.06 s between waves
- extra output at 200 token/s beyond the 14 tokens of a lookup (multi2 30, multi4 68,
  multi8 130, join 24)
- 10 s of sampling padding once per run (the runner pads only before and after a run)

Applied to the sweep's composition, the model gives 0.42 h against the observed 0.417 h.
The 128K waves take 47% of the evaluation time. `longdiag.estimate()` reproduces these
figures, and the freeze record stores them by window.

- **VRAM.** During the sweep, VRAM used was 28,926,263,296 B (26.9 GiB) at rest and
  peaked at 30,448,824,320 B (28.4 GiB), out of 34,208,743,424 B (31.9 GiB). This plan
  stays at or below 128K. **Stop above 32,212,254,720 B (30.0 GiB).**
- **Host memory.** `MemAvailable` stayed above 10,798,272,512 B (10.1 GiB). `SwapFree`
  varied between 0 and 1,409,024 B, so the 4 GiB swap stayed practically full. The
  server's `VmSwap` stayed 0.
  **Stop if `MemAvailable` falls below 2 GiB or the server's `VmSwap` rises above 0.**
  The collector holds the corpus and cached token arrays, at most a few hundred MB.
- **Power.** The cap read 250 W. `power1_average` exceeded 250 W in 5,028 of 15,100
  samples, with a peak of 327 W. This design only observes and reports that
  distribution next to any energy figure. It neither proposes a different cap nor
  attributes a cause. A cap reading other than 250,000,000 µW invalidates the run
  identity.
- **Disk.** The sweep wrote 9.2 KB of records per wave and 8.5 MB of samples per hour.
  Expect about 47 MB for the evaluation and 2.7 MB for the pilot, plus 12.5 MB of corpus.
  Reserve at least 1 GB.
- **Instance.** The runner needs an idle server without other traffic. It stops on
  unaccounted requests. `longserve run` refuses port 8086, the production endpoint,
  on any host before it connects. The sweep peak leaves no VRAM for a second instance of this size.
  A collection therefore **requires operator approval** for a production outage in
  three windows: pilot and gate review (about 30 minutes), `core` (about 1.7 h, 2.5 h
  pessimistic) and `length` (about 2.4 h, 3.6 h pessimistic), plus setup and
  verification.
- **Record with every run.** Pass `--bdf` so that the manifest records
  `sensors.power_cap_uw`, and write `ls02-instance.json` with the fields above.

### Stopping criteria

The runner stops by itself on interference, capacity changes, foreign receipts,
contaminated history and transport failures. The operator also stops between waves on:

- any preparation failure, a `cache_mismatch` on a cold wave, or truncation of a
  single-value answer
- VRAM, memory or `VmSwap` beyond the limits above, a cap other than 250 W, or GPU
  temperature beyond the operator's limit
- three consecutive waves above twice the calibrated time for their window
- elapsed time above 1.5 times the block estimate, or the end of the approved window

Never stop or extend because of observed accuracy. To resume, keep the partial run and
start a new run directory with the remaining waves:

```sh
"$py" -I -m benchmancer.ls02_analysis tail --plan "$bench/examples/ls02/ls02-eval.json" \
  --block core "$work/ls02-e1" --out "$work/ls02-e2-plan.json"
```

`tail` keeps the frozen order and IDs. It prints the SHA-256 of the file it writes.
Pass **that** digest to `--approved-plan` for the resumed run. Keep both the original
plan digest and the tail digest with the runs. `analyze` checks every wave of the
resumed run against the frozen plan. `analyze` accepts several run directories in
order. It uses the first submitted attempt of each wave, reports later attempts as
`repeats_ignored` and rejects waves that are not in the frozen plan.

## Procedure (not executed)

Use the [installation](longserve.md#install-and-check-offline) and
[collection](longserve.md#collect-on-a-dedicated-instance) steps with this checkout,
a dedicated `url` and these plans. Verify every closed run with `verify_longserve`
before analysis.

```sh
plans="$bench/examples/ls02"
"$py" -I -m benchmancer.longdiag check "$plans"
"$py" -I -m benchmancer.ls02_analysis render --corpus "$work/sources.json" \
  --plan "$plans/ls02-pilot.json"                    # byte tokenizer, offline
"$py" -I -m benchmancer.longserve run --url "$url" --model "$model" --profile "$profile" \
  --corpus "$work/sources.json" --plan "$plans/ls02-pilot.json" \
  --approved-plan 5458edfaa3f9d45fd04352541495590eac2c7c8ff7d4a5c3cef69c14d2d9c7cd \
  --bdf "$bdf" --server-pid "$pid" --out "$work/ls02-p1"
# write "$work/ls02-p1/ls02-instance.json", then:
"$py" -I -m benchmancer.ls02_analysis analyze --freeze "$plans/ls02-freeze.json" \
  --plan "$plans/ls02-pilot.json" "$work/ls02-p1" --out "$work/ls02-pilot-analysis.json"
```

`--approved-plan` is an optional guard. `longserve run` refuses to start before any
connection unless the plan file has that SHA-256. Without the flag, behaviour is
unchanged.

`longserve run` **always** refuses port 8086 on any host (`DENIED_PORTS`) before it
connects, because that is the production Tintero endpoint. `--deny-url URL`
(repeatable) refuses further endpoints, compared by lower-cased host and port. Host
aliases are not resolved, so `localhost` and `127.0.0.1` are different entries; list
each spelling you need to deny. There is no
override. Use a different port for the dedicated instance. This is the only default
behaviour that changes. The runner already accepts loopback addresses only.

## Certification (later, separate)

This exploratory plan cannot certify a cell. A later certification needs its own
frozen plan:

- at least 30 fresh distinct seeds per certified cell, chosen before collection
- one attempt per seed, with no invalid or unsent waves
- the existing gate: a Wilson 95% lower bound of at least 0.8 on exact retrieval
  ([denominators](longserve-report.md#denominators))
- for abstention cells, the same bound on correct abstention, plus the upper bound of the
  false-positive rate

Exploratory results never count toward certification.

## Compatibility and API

- **Case protocol.** It stays `longserve-1`. `VERSION` is part of the corpus digest and of
  every salt. The 15 original families produce byte-identical records, keys, identities,
  salts and byte-tokenizer renders. [`test_longcases_compat.py`](../tests/test_longcases_compat.py)
  checks them against a snapshot from the unchanged 0.2.0 generator. New families and the
  new `SIDE_GAP` constant are additive.
- **Receipt verification.** `verify_longserve` compares `manifest["modules"]` with the
  installed `long*.py` files. This change edits `longcases.py` and `longserve.py` and adds
  `longdiag.py`. **Runs recorded with 0.2.0, including the sweep, must be verified with
  the 0.2.0 release** (tag `v0.2.0` or its wheel). Never rewrite their manifests. LS-02
  runs must be collected and verified with a checkout whose module digests equal `modules`
  in the freeze record.
- **Analysis versioning.** `ls02_analysis.py` is deliberately not a `long*.py` module. It
  carries its own `ANALYSIS_VERSION`, and its output records its SHA-256. Fixing the
  analysis changes neither run manifests nor the freeze record.
- **Changes since the first draft**, for code that builds on it:
  - `classify`, `roles`, `parity`, `render`, `collect`, `analyze`, `summarize_cell`,
    `tail` and `ByteCodec` moved to `benchmancer.ls02_analysis`. They remain importable
    from `benchmancer.longdiag`, and `python -m benchmancer.longdiag render|tail|analyze`
    still works.
  - `analyze` gained `freeze=`, and `tail` gained `block=`.
  - Blocks are now `core` and `length`, no longer `primary` and `extension`.
  - Contrast entries gained `mechanism`, `tier` and `metric`, plus `p0` and `alternative`
    for binomial contrasts.
  - Cells carry `block` instead of `tier`.
  - `_mirror` families are no longer planned.
- **Changes in protocol 3:**
  - Adds the family `lookup_keyless` and the functions `longdiag.keyed_sides()`,
    `longserve.denied()`, `longserve.endpoint()` and `longserve.DENIED_PORTS`, plus the
    `--deny-url` option.
  - `exact_id_competitor/*` contrasts are renamed `exact_id_wrong_env/*`. The pooled
    `competitor_side/*` contrasts are split into per-depth entries with `group` and
    `reading`.
  - Contrasts gained `keyed_sides_vary`. The analysis output gained `heterogeneity`.
  - `tail` prints the digest of its output file.
  - `Case`, `Corpus`, `Renderer`, `scenario`, `VERSION`, `CORPUS_SHA256`, `canonical` and
    `sha` are unchanged. The digests of `longcases.py`, `longserve.py` and `longdiag.py`
    change, so any stacked freeze that records `long*.py` digests must be regenerated.
- Results in `results/` and the M11–M13 identifiers are unchanged.

## Limitations

- Only English is planned. Spanish adds a translation factor and roughly doubles the time.
- With the target fixed, moving the competitor from before to after also changes its
  absolute position. The fixed ±20-point gap separates side from distance, not from
  absolute position.
- Renamed records keep the registry schema. Their positions still follow the v1 layout
  and so co-vary with the target depth. They are lexically unrelated, not absent.
- `lookup_alias` depends on the `live` = production reading.
- Each instance is attempted once at temperature 0. The pilot repeats are the only check
  of determinism.
