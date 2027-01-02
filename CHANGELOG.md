# Changelog

## Unreleased

### LongServe results

- Publishes the exploratory 2027-01-01 R9700 sweep under `results/longserve/2027-01-01/`
  as aggregate rows only. The energy figures are GPU telemetry estimates with a 250 W
  configured power cap. `benchmancer.sweep_audit` recomputes energy independently,
  classifies failures from recorded evidence and rebuilds the public tables. It is
  not a `long*.py` module, so it leaves the verifier's module digests unchanged.

### LongServe memory design

- Adds [ADR 0001](docs/adr/0001-heterogeneous-memory-evaluation.md), a draft
  [heterogeneous-memory protocol](docs/longserve-memory.md) with a non-runnable sample plan, and a
  separate [Tintero observability proposal](docs/proposals/tintero-memory-observability.md).
  It records that the current Qwen4 backend reports no native KV format or tier; the source
  predicts Q8 for the sweep, but nothing recorded it. Design
  only: no Tintero change and no inference.

### LS-02 diagnostics (design only)

- Adds matched variants of lookup and absent. `_nostaging` and `_unrelated` rename
  competitors. `lookup_keyless` and `absent_keyless` remove competing keys. `_before`
  and `_after` place the same-ticket competitor 20 points from the target.
  `lookup_alias` (`live`) and `lookup_lexical` (`products`) change one record's wording.
  `lookup_aliasdef` defines `live` as production in its instructions, and
  `lookup_glossary` adds the same sentence to the unchanged case as a control.
  The first draft's `_mirror` variants remain but are not planned. Existing families
  are byte-identical to 0.2.0, pinned by a regression snapshot.
- Adds `benchmancer.longdiag` and the frozen protocol `ls02-diagnostics-4` in
  [examples/ls02](examples/ls02). It has a pilot of 68 waves (66 cold, 2 in a separate
  `cache-reuse` block), an evaluation of 1,380 waves in two self-contained blocks
  (4.20 h estimated) and a separate paired ES/EN subset of 560 waves (1.49 h), with run
  identity, parity limits, a cold-cache gate and 64 contrasts (6 primary, 37 secondary,
  21 exploratory ES/EN). The campaign is exploratory with 10 seeds per cell and is
  **not a statistical certification**. A certification subset (at least 30 disjoint
  seeds per cell, preregistered acceptance criteria) is specified but not frozen or run.
- Adds `benchmancer.ls02_analysis`, versioned separately. It covers outcome categories
  (including `format`, `value_format` and `calculation`), Holm and Benjamini–Hochberg
  adjustment, McNemar with Newcombe's paired interval, Fisher, and checks of run
  identity and parity. A non-answer (`UNKNOWN`, `N/A`, empty…) for an undefined `live` alias is
  `alias_convention`, and a cold wave without per-request cold-cache evidence is
  `cache_mismatch`; neither is scored, and a cell with more than 10% `cache_mismatch` is
  flagged. `drift` and `cache-gate` check ES/EN matching and the cache evidence of the
  pilot or of a closed block offline. An incomplete pilot fails the cache gate. `render`
  and `drift` can use a dedicated instance's exact tokenizer (`--url`), without
  generating, as the required gate before the ES window. See the [design](docs/longserve-diagnostics.md). No collection
  has been run.
- `longserve run --approved-plan SHA256` optionally refuses any other plan file.
  `longserve run` always refuses port 8086, the production endpoint, and `--deny-url`
  adds further endpoints.
- A request whose collector group is not `complete` (contaminated or unavailable history,
  guard events, no group row) is `group_invalid`: a failed attempt kept in the
  denominator, reported per cell and per contrast arm with a 10% flag, and a
  `cache-gate` failure.
- Verify runs recorded with 0.2.0 using the `v0.2.0` release. The module set has changed.

### LS-03 evidence-grounded task ladder (offline)

- Adds `benchmancer.ladder` with eight families (`chain`, `impact`, `aggregate`,
  `conflict`, `claims`, `regression`, `consolidate`, `continuity`). They cover the N2–N5
  capabilities that the [coverage review](docs/longserve-ladder.md#coverage-review)
  found partial or missing. Each family has a paired `_plain` distractor control.
  `chain`, `conflict` and `consolidate` also have a `_gap` abstention control.
- Oracles are computed from a structured world, never from prompt text. A reference
  solver in the tests reads only the prompt, asserts a unique match at every lookup and
  reproduces every answer key. Counterfactual pairs (`world(task, counterfactual=True)`)
  change only the decisive record field, and the answer with it. The grader scores format, facts,
  decision, evidence (missing, wrong, fabricated), abstention and leaks separately.
  Fabricated non-numeric citations count in the citation total and lower precision.
  Citations are normalised (`123.`, `[123, 456]`, `REF-123`, `REF 123`, `REF123`), only ASCII
  digits make a REF (`²` is fabricated, not a crash), and recall is 1 when no citation is expected.
  Explanations use the pinned rubric `ladder-rubric-11` (items unchanged since v6; since v10 it also declares the integrity gates, and v11 adds the corroboration family, a stricter full-answer base, the hashed tuning record, experimental families and the campaign rule), which scores 0 unless the decision,
  the facts and at least one supporting citation are correct. Its item A6 requires 12 words
  of prose, excluding REFs, labels and generated identifiers. It measures the presence of
  prose, not its quality. `auto` is never reported without
  the human items. Competing hypotheses and reports must be accepted or rejected.
- Generators follow one principle: irrelevant surface features (magnitude, frequency,
  position, order, wording, length, symptoms, number of sources, record types and counts,
  class distribution, identifier patterns) are balanced between the answer and its designed
  competitor, and `_gap` substitutes share every surface pattern with a base distractor. Every
  identifier of one kind in a case shares one letter/digit pattern.
- Adds `benchmancer/integrity.py`, a reusable integrity battery. It has surface feature
  extractors, rule families (magnitude, frequency and counts, co-occurrence, position,
  length, lexical n-grams, negation, source types, record counts, question overlap,
  identifier patterns and pattern twins, since `ladder-8` record-header multisets,
  graph shape and a grammar of naive aggregation readings, and since `ladder-9` k-hop and
  degree traversal from the question's ids and per-node value ranks, since `ladder-10`
  one-dimensional projections of the records that name the question's ids, and since
  `ladder-11` value corroboration: how many other records repeat the asked entity's values as
  written, and each candidate's), learned
  baselines (stump over every threshold, OR-lexicon, logistic regression, boosted stumps,
  k-nearest neighbours, logistic and boosted candidate rankers), exact REF-list predictors,
  full-answer predictors, Wilson intervals and record and rendered-text diffs.
  `tests/test_ladder_shallow.py` applies it to every family, pools `_gap` with its
  positive cases, checks true-vs-competitor symmetry pooled and per depth and `_gap`-vs-positive
  symmetry on every count feature, and keeps every shortcut from the
  `ladder-2` to `ladder-10` reviews as a regression rule; those rules also run without the
  learners in the default suite and CI. Traversal, projection and corroboration rows are gated
  for every family, and question-overlap rows only on copied values. The base of a full answer
  is at most the rate of the most common decision tuple (since `ladder-11`). Rules are fitted on
  tuning seeds (gate base + 0.08, every seed at every depth, declared in the rubric) and scored
  once on the new reserved seeds 950,000–950,599 (gate base + 0.15); no gated row of a campaign family exceeds base + 0.15 or even the tuning margin (largest +0.04 of 518 gated rows), the rules of the review of `ladder-10` score 0.50 (base 0.50), no symmetry flag; `claims`, experimental, is reported separately. The tuning gate (two runs, both disclosed) ends with one row over base + 0.08, the `conflict` value boosted ranker at 0.582, which is at base by construction and on fresh seeds (0.494) and is not exempted, and the input hashes match before and after the run. The tuning gate ran once on the frozen code, with its inputs hashed before and after ([tuning record](docs/longserve-ladder-tuning.md)); the battery runs in parallel worker processes and prints its progress
  ([report](docs/longserve-ladder-integrity.md)). The
  adversarial solvers of each pass are kept in `tests/test_ladder_adversarial.py`. Every
  burned seed set (the earlier reserved sets and the reviewers' seeds) is recorded and never reused. Passing is not proof that no shortcut exists. Earlier findings, now fixed:
  - `ladder-3`: the "was already failing" hypothesis and the `FAILED` status decided
    `regression`, the majority `queue_depth` value decided `conflict`, and a three-word
    lexicon decided `continuity`.
  - `ladder-4`: the decoys were the largest values in `aggregate`, the other ticket's
    symptom decided `regression`, and the raw log sided with the majority in
    `consolidate`. `_gap` controls were detectable by a phrase or a link count, and a
    lexicon memorised the `continuity` wordings.
  - `ladder-5` (rejected by independent review): one word count separated `conflict_gap`
    and `consolidate_gap` from their positives; the `chain` primary position and the
    pool registry leaked the pool; the `aggregate` debug correction decided `max_node`;
    the `regression` blame hypothesis always named the culprit. Its tuning and reserved
    procedure was also found too loose.
  - `ladder-6` (rejected by independent review): the orphan pool that the `chain`
    counterfactual swaps in had the true pool's letter/digit pattern, so a question-blind
    "pattern twin" rule found the pool in 98% of the cases, and `impact` had the same flaw.
    The battery reduced identifiers to their kind and did not see it. Also: a third partial
    reading of `aggregate` (+0.077), the `claims` build measurement count (+0.083), versioned
    family names in judge lineage, and a crash on non-ASCII digits in a REF list.
  - `ladder-7` (rejected by independent review): `conflict_gap` and `consolidate_gap` were
    separable from their positives by a duplicated record header; two naive readings of
    `aggregate` outside the three it controlled named `max_node` in 0.79 and 0.68 of the
    cases; the production record whose build appears once solved `conflict`+`_gap` without
    the question; the longest path of `impact`'s unrelated chain told the count; lineage did
    not match family names as token prefixes (`QwenLong`, `FuseO1-DeepSeekR1-QwQ`). `ladder-8`
    swaps roles instead of records in `conflict` and `consolidate` (the same header multiset
    up to the asked build), joins `impact`'s two trees under one shared component, draws
    `aggregate` values from a maximum-entropy tilt that bounds 470 naive readings at once,
    mirrors the other ticket in `continuity`, and adds the structural rule families that
    found or would have found each of these. Its own adversarial pass (29 question-blind
    solvers on seeds 81,000,000–81,000,599) found one more shortcut before the freeze
    (`consolidate`, 0.80), fixed on tuning seeds.
  - `ladder-8` (rejected by independent review): the `aggregate` tilt bounded each naive
    reading's agreement with `max_node` only from above, so readings it did not cover solved it
    question-blind (the node of the median release value 0.83, the node of the smaller
    correction 0.82, a `total` reading 0.65); in `impact` a 2-hop reader, degree readers and the
    sibling's tree size gave the count (0.74, 0.76 and 1.00); lineage matched family names only
    as token prefixes; the adversarial solvers were not in the repo; the review rules ran only
    with the opt-in battery. `ladder-9` reduces both families instead of patching them:
    `aggregate` no longer asks `max_node` and draws every value uniformly, and `impact` asks
    whether one named component fails, with the target's and a twin's trees exchangeable, after
    linear programs over every tree shape within ten records showed that no design of the count
    brings every k-hop, degree and component-size reader to base. It adds the traversal and
    value-rank families, comparisons between corrections and median and k-th selections to the
    reading grammar, substring lineage, a fast default run of every review rule, the
    adversarial solvers and input hashes before and after the reserved run.
  - `ladder-9` (rejected by independent review): in `conflict_gap` the asked build's records
    named another component, and the component only once, so two rules decided `_gap` at 1.000
    without reading production or staging (a full answer built on one was correct and grounded
    in 0.75); the traversal exemption outside `impact` had hidden it. Also a one-sided
    re-score of tuning rows, lineage that missed same-vendor and short-family names (`ChatGLM3`,
    `TinyPhi`, `MiniGPT4`), and an adversarial test gated at + 0.15 that turned solver
    exceptions into empty answers. `ladder-10` gives every build one production and one staging
    record of the component, one `queue_depth` and one `queue_limit` record, so only which key
    sits in production decides; gates traversal everywhere and question overlap only on copied
    values; adds the projection family, the reviewer's rules and projections as regression
    rules, conflict solvers that ignore production and staging, a tuning gate at every depth
    declared in the rubric, alias and camel-case lineage, and the base form of the `impact`
    counterfactual record.
  - `ladder-10` (rejected by independent review): whether another record repeats the asked
    build's value decided both `_gap` controls. In `conflict_gap` the manual and the reports
    repeated r1's production value but never r3's staging one, so "answer the asked build's
    `queue_depth` value only if a report or the manual repeats it" scored 0.889 (B1); in
    `consolidate_gap` the startup log stated a value no report stated (B2). Also `MiniGPT4`
    mapped to openai, and the full-answer base was an upper bound. `ladder-11` has the manual and
    the two reports state the three role values as a permutation, gives `consolidate` four raw
    logs (performance and startup, each with the true and the wrong value) so that the asked
    log's value is repeated alike in both variants, adds the corroboration family, the
    reviewer's two readings as regression rules and solvers, corroboration solvers for every
    family, the decision-tuple full-answer base, a parallel tuning battery with progress output
    and a hashed tuning record, and the lineage aliases (minigpt, vicuna and llava are llama,
    command and aya cohere, internvl internlm, moonshot kimi).
  - `claims` is excluded from the initial campaign (experimental) under the campaign rule:
    `ladder-11`'s own corroboration audit found that whether another build's measurement
    repeats a claimed value tells CONTRADICTED from SUPPORTED (0.75 per claim against 0.38), and
    with ten records how many records state a claimed value and how many records of other
    builds state it cannot both be balanced, because their difference is the label.
- `ladder render --tokenizer` prepares every wave with the server's tokenizer files,
  offline, as a prerequisite before any window. The 8K and 128K extensions are separate
  blocks, and an 8K wave that fails to prepare is skipped, not a stop.
- Adds the hybrid explanation evaluation ([docs](docs/longserve-ladder-evaluation.md),
  `ladder_review.py`, `ladder-review-v9.json`, `ladder-judge-prompt-v1.txt`). Deterministic
  fields are final. An independent judge, pinned by model, version, prompt SHA-256, rubric
  and temperature 0, gives provisional scores only. A blinded, seeded, stratified human
  sample (family × outcome × judge band) gives the definitive scores, with Krippendorff's α,
  Cohen's κ and Fleiss' κ:
  - The judge must differ from every listed evaluated model after id normalisation and by
    lineage (family stem through an alias table, e.g. QwQ → qwen). Distilled, merged and
    fine-tuned names count the base family too (`deepseek-r1-distill-qwen-32b` is both
    deepseek and qwen), and versioned names count by stem (`Qwen2.5-Llama3-Merge` is qwen
    and llama). Known family names of four letters or more also match anywhere inside a
    token, across digits (`QwenLong-L1-32B` is qwen, `Hermes3Llama-8B` is llama,
    `DeepSeekR1DistillQwen-32B` is deepseek and qwen). Same-vendor names map through aliases
    (`ChatGLM3` is glm; `MiniGPT4`, `vicuna` and `llava` are llama; `command` and `aya` are
    cohere; `internvl` is internlm; `moonshot` is kimi), and shorter families match whole
    camel-case parts (`TinyPhi` is phi), except inside a token that is an alias as a whole;
    such matches fail safe (`OLMo` is not o1, `dolphin` is not phi, `ollama/qwen2.5` is qwen). Every evaluated model needs a declared family.
  - Raters see records in REF order, so the depth is hidden.
  - Undefined agreement is reported as not estimable.
  - Human effort is estimated at 4.35 h per rater per configuration, and at most 11.6 h
    (165 items), the maximum the sampling rules allow.
- `correct` now depends only on the decision and factual fields. The new `grounded` field
  also requires clean justification, no leak and an explanation. A correct justification
  or explanation never compensates a wrong decision.
- Keeps 10 seeds per cell as an exploratory campaign. A certification subset is
  specified, not frozen: 30 disjoint seeds per cell, a Wilson lower bound ≥ 0.70 on both
  `correct` and `grounded`, and no leak anywhere in the run.
- Versioned as `ladder-11`, outside `long*.py`. `ladder-1` to `ladder-10` were revised after
  independent reviews, before any collection. `ladder-11` is the final review round of this
  phase under the operator's cap, with this campaign rule: "If the ladder-11 review finds a blocker, the affected variant or family (according to the real scope of the problem) is excluded from the initial campaign, keeps its implementation as experimental, is documented as a limitation, and contributes nothing to certification scores. No ladder-12 in this phase."
  Earlier rubrics, snapshots and review
  specs stay unchanged. The rejected `ladder-5` to `ladder-10` plans are kept in
  `examples/ls03/rejected/` with unchanged plan bytes and a `rejected` status. The explanation field `gated` is now `zeroed`. v1 and LS-02 families, module digests and
  receipts are unchanged. Adds a pilot and evaluation plan in [examples/ls03](examples/ls03),
  frozen as a **candidate** pending an independent review of `ladder-11`. The
  [physical campaign](docs/longserve-ladder-campaign.md) awaits that review and operator approval.
  No collection has been run.

## 0.2.0 — 2026-12-27

### LongServe v1

LongServe is an optional suite for a dedicated local Tintero instance. The existing
50-task evaluation, published runs and standalone `longctx` suite remain unchanged.
LongServe uses Python 3.10+ and the standard library. Git supplies the pinned corpus.

- [#24](https://github.com/choruzo/Benchmancer/pull/24) adds a reproducible corpus,
  bilingual cases, exact edit boundaries and separate strict and content scores.
- [#25](https://github.com/choruzo/Benchmancer/pull/25) adds optional Linux host,
  process and AMDGPU sampling with coverage checks for energy estimates.
- [#26](https://github.com/choruzo/Benchmancer/pull/26) validates streaming replies
  and records cancellations on a loopback Tintero server.
- [#27](https://github.com/choruzo/Benchmancer/pull/27) rebuilds request and wave
  metrics offline, preserving failed and missing work.
- [#28](https://github.com/choruzo/Benchmancer/pull/28) runs concurrent plans, checks
  shared history and detects private receipts from other sessions or earlier waves.
- [#29](https://github.com/choruzo/Benchmancer/pull/29) verifies a closed collection
  against its recorded inputs and emits a reproducible receipt. Stable summation
  keeps the fairness calculation consistent across Python versions.

See the [installation and collection guide](docs/longserve.md), [offline example](examples/longserve_offline.py)
and [ten-request plan](examples/longserve-smoke.json). Store the exact collector,
plan, corpus and original run together in private storage. A receipt records integrity
and counts. Check the scores and completion counts separately. Use the matching collector
when reviewing earlier runs.
