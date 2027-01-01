# LS-03: evidence-grounded task ladder (offline)

[LongServe](longserve.md) · [Cases](longserve-cases.md) · [LS-02 diagnostics](longserve-diagnostics.md) · [Proposed campaign](longserve-ladder-campaign.md) · [Module](../benchmancer/ladder.py) · [Rubric](../benchmancer/ladder-rubric-v5.json) · [Explanation evaluation and certification](longserve-ladder-evaluation.md) · [Integrity report](longserve-ladder-integrity.md)

LS-03 ([#32](https://github.com/choruzo/Benchmancer/issues/32)) adds harder LongServe
tasks that matter for software engineering and multi-agent work. Each one needs
evidence from several records, a rule and a decision. Longer prompts or more
distractors alone do not make a task harder. This phase is **offline only**. No
inference ran and no server was contacted. No GPU, power cap, memory, swap or
service setting was touched. The [physical campaign](longserve-ladder-campaign.md)
is a proposal that needs explicit operator approval.

The ladder is an optional LongServe extension. It does not renumber or rewrite
M11 ([#14](https://github.com/choruzo/Benchmancer/issues/14)), M12
([#15](https://github.com/choruzo/Benchmancer/issues/15)) or M13
([#18](https://github.com/choruzo/Benchmancer/issues/18)). See [coordination](#coordination-with-the-roadmap).

## Difficulty ladder

| Level | Capabilities |
|---|---|
| N1 Retrieval | exact retrieval; multiple independent values |
| N2 Relational | joins across documents; aggregation and calculation; dependencies between components; indirect references |
| N3 Contradictions | incompatible versions of a configuration; obsolete documentation against current evidence; contradictory reports; unsupported claims; abstention when evidence is insufficient |
| N4 Technical diagnosis | logs, code and documentation together; incorrect configurations; cause of a functional regression; selecting the supporting evidence; discarding hypotheses that the evidence contradicts |
| N5 Continuity between agents | handoff; consolidating specialist reports; contradictions between reports; recovering earlier decisions; adapting to new evidence; keeping constraints across turns |

## Coverage review

The review covers all 29 families on the PR base: the 15 of LongServe v1 and the 14 LS-02
variants of `lookup` and `absent` ([#35](https://github.com/choruzo/Benchmancer/pull/35),
protocol `ls02-diagnostics-3`). Line numbers refer to `benchmancer/longcases.py` at
LS-02 commit `2aecec9` (unchanged from `6461885` for `longcases.py`). LS-02 protocol
`ls02-diagnostics-4` (`715c233`, merged here) adds `lookup_aliasdef` and its control
`lookup_glossary`, where the system text defines `live` as production. They are N1 retrieval
variants and do not change any status below.
A capability counts as **covered** if an existing family's oracle *scores* it.
Prose that is only checked for presence, as in `diagnose`, does not count.

| Level | Capability | Existing families | Status | Evidence in code | LS-03 |
|---|---|---|---|---|---|
| N1 | Exact retrieval | `lookup` and its LS-02 variants `_distinct`, `_nostaging`, `_unrelated`, `_mirror`, `_before`, `_after`, `_alias`, `_lexical`, `_keyless` | covered | `scenario` L272–279; `_variant` L408–455 | — |
| N1 | Multiple independent values | `multi2`, `multi4`, `multi8` | covered | L290–296 (release vs debug per key) | — |
| N2 | Join across documents | `join` | covered (one hop, two records) | L297–306 (`cluster` in ticket and inventory) | `chain` overlaps partially: it is also a cross-document join. It is added for the multi-hop indirection and the same-service competing path, which `join` lacks |
| N2 | Aggregation and calculation | `join` (one subtraction) | partial | L306 `free = total − reserved`. No sum, count or argmax over a set | **`aggregate`** |
| N2 | Dependencies between components | — | not covered | No family has a dependency graph | **`impact`** |
| N2 | Indirect references | `join`; `manual`/`code` (label → variable) | partial | L301–306, L307–323. One hop at most, no competing path | **`chain`** |
| N3 | Incompatible configuration versions | `revision`; `manual`/`code` (stale vs approved exception) | partial | L280–289 and L316–317 select the valid *version* of one value. No family has two configurations that cannot both hold, checked against what is deployed | **`conflict`** (deployed config and runtime vs draft config and manual) |
| N3 | Obsolete documentation vs current evidence | `manual`/`code` | partial | L316 `stale settings` is a record, not documentation disagreeing with runtime evidence | **`conflict`** |
| N3 | Contradictory reports | — | not covered | No family has two reports with incompatible claims | **`conflict`**, **`consolidate`** |
| N3 | Unsupported claims | — | not covered | No oracle labels a claim as unsupported | **`claims`** |
| N3 | Abstention with insufficient evidence | `absent` and its LS-02 variants, including `absent_keyless` | partial (retrieval only) | L272–279 (`UNKNOWN`); no abstention in reasoning tasks | `_gap` controls of `chain`, `conflict`, `consolidate`; `UNSUPPORTED` in `claims` |
| N4 | Logs, code and docs together | `diagnose` | partial | L324–360. Manual and parser lines plus an incident description, no logs | **`regression`** |
| N4 | Incorrect configuration | `diagnose` | covered | L353–360 (variable, default, minimum value, both REFs) | — |
| N4 | Cause of a functional regression | — | not covered | — | **`regression`** |
| N4 | Selecting supporting evidence | `diagnose`, `manual`, `code`, `revision` | partial | A fixed pair of REFs, scored by exact equality only | Every LS-03 family scores an evidence *set* with precision, recall, wrong and fabricated REFs |
| N4 | Discarding contradicted hypotheses | `diagnose` | partial | L333 and L341 (reviewer idea). Only in unscored prose (`grade(explain=True)`, L475–479) | `regression` `accepted`/`rejected` fields over two competing hypotheses, and a versioned rubric |
| N5 | Handoff | `handoff` | covered | L361–379 (own build, peer `next_build`, private receipt) | — |
| N5 | Consolidating specialist reports | `agents`, `handoff` | not covered | Each role reads only its own record (L380–388) | **`consolidate`** |
| N5 | Contradictions between reports | — | not covered | — | **`consolidate`** |
| N5 | Recovering earlier decisions | `handoff` (`next_build`), `edit` | partial | L378 retrieves a peer value; L265–271 replaces a value. No decision is recovered | **`continuity`** |
| N5 | Adapting to new evidence | `edit` | partial | L268: the second turn changes one record. Nothing earlier has to be revised | **`continuity`** |
| N5 | Keeping constraints across turns | — | not covered | — | **`continuity`**, *partial*: the turns are a transcript quoted inside one prompt, not real chat turns ([limitations](#limitations)) |

Every N1 capability is already covered. The ladder adds no retrieval family.

## New families

Each new family targets a capability marked *partial* or *not covered*. The last
column explains why an existing family could not simply be extended. Extending one
would change its bytes, and v1 and LS-02 families must stay byte-identical.

| Family | Level | Records | Keys (string values) | Decision labels | Why a new family |
|---|---|---|---|---|---|
| `chain` | N2 | 3 links: production manifest → profile catalog → pool registry. Also a staging path for the same service, a canary and a development manifest whose profiles have no link, and two orphan pools | `decision`, `pool`, `owner`, `evidence` | `RESOLVED`, `INSUFFICIENT` | `join` has one hop and no competing path that shares the queried identifier. `_gap` links the canary profile to an orphan pool instead of the production link, so both variants have two unlinked manifests and two unlinked pools |
| `impact` | N2 | 7–10 component records: 2–3 transitive dependents (with an optional branch when there are 2), an unrelated chain of two to four hops to the leaf, the leaf, and two decoys with a dev-only and a removed edge to the target. The last affected component also declares a dev-only edge. "Has any runtime dependency" never gives the answer, and the record count does not give the affected count ([battery](#integrity-battery)) | `affected`, `count`, `evidence` | — | No family has a graph |
| `aggregate` | N2 | 3 release node reports, the correction of one, 3 debug reports (one per node) and a correction of a debug report | `total`, `max_node`, `evidence`, `superseded` | — | `join` has one subtraction and `multi*` has no arithmetic. All values are drawn from the same range. The corrected node and a decoy node are each named by a correction and a debug report, so co-occurrence does not find the superseded report. In a quarter of the seeds the corrected node's two values are the lowest and highest release values, so skipping the correction finds `max_node` half of the time |
| `conflict` | N3 | The production dump or config of the asked build, the same record type for the previous build, the manual, two reports from different roles, a staging record of the previous build, a draft config and another component's record | `value`, `decision`, `evidence`, `accepted`, `rejected` | `UPDATE_DOCS`, `DOCS_OK`, `INSUFFICIENT` | `manual`/`code` never make documentation disagree with runtime evidence and have no abstention. The production value and the previous build's value are each stated by one record of the same type and by 0–2 reports (split symmetrically), and the manual matches either one in a third of the seeds. Only the build named in the question separates them. `_gap` shows the staging record of the asked build (same component and value) instead of the production one |
| `claims` | N3 | A summary with 4 claims and two measurements per metric, of the same build or of older builds | `C1`–`C4`, `evidence` | `SUPPORTED`, `CONTRADICTED`, `UNSUPPORTED` | No oracle distinguishes a contradicted claim from an unsupported one. Each summary has at least one claim of each label. Older builds repeat the claimed value with probabilities (1/4 supported, 3/4 contradicted, 1/2 per decoy unsupported) chosen so that the number of records stating it carries as little about the label as two records allow |
| `regression` | N4 | CI logs of r and r+1 with the test order shuffled per log, three commit diffs of equal length, a manual line, two hypotheses from different roles and another ticket's CI log of r or r+1. Both failing tests show an `expected 'X', got 'x'` symptom with the same three status wordings | `decision`, `commit`, `evidence`, `accepted`, `rejected`, `explanation` | `REGRESSION`, `PREEXISTING` | `diagnose` has no logs, no regression and no scored hypothesis. The asked test is a regression in half the seeds and already failed in r in the other half. In both classes one hypothesis says the test was already failing (naming another commit of the range) and one blames the lowercasing commit, each in three wordings of the same mean length, two with a negation, in random order. So neither the phrasing, the commits named nor how often each is mentioned decide. Test states have three phrasings each (`PASSED`/`ok`/`passed in`, `FAILED`/`ERROR`/`broken`) |
| `consolidate` | N5 | The raw performance log of the build, the raw performance and startup logs of an older build, three latency reports (one or two agree with the raw log), security and documentation reports, a stale report and a private note | `decision`, `blocking`, `evidence`, `rejected`, `explanation` | `RELEASE`, `BLOCK`, `INSUFFICIENT` | `agents`/`handoff` never consolidate. The true and the wrong latency have two or three agreeing sources each, with the same distribution, so no majority or minority rule decides. `_gap` shows the startup log of this build (with the same values) instead of its performance log. Also tests that a private token is not forwarded |
| `continuity` | N5 | Turns 1–5 of one session: a constraint at turn 1, a standing decision, new evidence and two proposals. Three turns of another ticket (a permission, a decision and news of the same shapes) are the decoys | `option`, `superseded`, `evidence`, `rejected` | `A`, `B`, `C` | `edit` swaps a value. The standing decision holds while a node stays (move the cache to it) or while it leaves (move the cache off it), and the news says the node leaves or stays, in six paired wordings each that differ only in where the one negation sits. The option follows from both records (`C` when the condition fails), so neither the wording nor the decision alone predicts it. `B` always breaks the turn-1 constraint. `rejected` holds every decision or proposal not adopted |

Every family and control is generated for both split values and both languages.
The families are `chain`, `impact`, `aggregate`, `conflict`, `claims`,
`regression`, `consolidate`, `continuity`, each base with `_plain`, and `_gap` for
`chain`, `conflict` and `consolidate`: 19 variants in total.

## Construction

- **Stable identity.** `Task(family, seed, depth, lang, split)` has a protocol-qualified
  `key`. Its `instance` is shared by both languages and all controls of the same base, seed,
  depth and split, and seeds every random choice (`random.Random("ladder-5/<instance>")`).
  `salt` selects the background order from the pinned corpus, as in LongServe v1.
  `split` is part of the instance, so pilot and evaluation tasks share no values, REFs or
  background files (the corpus splits files by digest).
- **World first.** Each generator builds structured entities (graph, values, verdicts,
  turns) and computes the answer key from them. The records are then written from the same
  entities. The oracle never parses rendered text. `tests/test_ladder.py` has a separate
  *reference solver* that follows the intended reasoning and sees only `(prefix, records,
  question)`. It asserts a single match at every lookup, so a case with two defensible answers
  raises. For 60 seeds × 3 depths × 2 languages × 19 variants (6,840 tasks, both splits), its
  answers are `strict`, `correct` and `grounded`. That shows each answer can be derived from
  the prompt and is unique under the stated rules.
- **Counterfactual pairs.** `world(task, counterfactual=True)` builds the paired world of a
  base family: the same draws, REFs, positions, question and records, except that the decisive
  record changes one field so that the expected answer changes (the pinned pool, the last
  dependency edge, the correction value, the production value, one measurement, the asked
  test's status in r, the raw latency or the paired wording of the news). A test checks, for
  100 seeds × 3 depths per family, that exactly one record and one " / " field differ, that the
  answer differs, and that the reference solver answers both. Pairs are a test instrument and
  never part of a plan.
- **Exact references.** REFs are 9-digit numbers drawn per instance. Expected evidence is
  a set of REFs, written ascending and comma-separated. `_validate` rejects any answer key
  that cites a record missing from the prompt, fact values not present as a whole token in
  the records, answers or REFs leaked in the question, duplicate records and records
  containing a REF marker. The renderer rejects any generated identifier that also occurs
  in the background. `longcases` already rejects ambiguous or mispositioned REF anchors.
- **Positions.** The primary record sits at `depth` in the base and in every control. It is
  always needed and never removed by a control: the production manifest or the pool's
  registry entry at random (`chain`), the first dependent (`impact`), a release report at
  random (`aggregate`), the manual (`conflict`), the summary (`claims`), the baseline CI log
  (`regression`), the performance report (`consolidate`) and the turn-1 constraint
  (`continuity`). A reader who knows the protocol can locate it (no other record is as close
  to 5, 50 or 95%), so it is chosen so that its position gives no answer: it is unique by
  record type, answer-neutral, or drawn at random among the needed records. `world()` rejects
  a task with no record at its depth. The others fill
  slots at least 5 points away (8, 16, 24, 32, 40, 60, 68, 76, 84, 92; ten since `ladder-4`; `chain`, `impact` and `consolidate` have up to 10 records), in a per-instance shuffled
  order. This varies the relative order of evidence and decoys across seeds.
- **Paired controls.** `_plain` removes only records tagged `distractor`. Its records, REFs,
  positions and oracle are otherwise those of the base, so the difference is the
  distractor effect. `_gap` removes the decisive record (the production link of `chain`, the
  production value of `conflict`, the raw performance log of `consolidate`) and shows a
  *substitute* at its position instead: a record of the same type with a wrong scope (the
  canary profile's link, the staging record of the same build, component and value, the
  startup log of the same build with the same values). Each substitute's only distinguishing
  token also occurs in a base distractor, so the base and `_gap` have the same record types,
  counts, identifiers, values and co-occurrences, and the learned classifiers of the
  [battery](#integrity-battery) cannot tell them apart (0.50). The question states what each
  field holds when the answer is to abstain. `chain_gap` keeps two unlinked pools, so the
  missing link cannot be inferred by elimination. Its oracle is the abstention
  (`INSUFFICIENT`/`UNKNOWN`), computed explicitly by the generator. The reference solver
  reaches it independently.
- **Bilingual equivalence.** Records, REFs, positions and oracle are identical in `en` and
  `es`. Only the system text and the question are translated. The records stay in English
  in both languages, as do labels and keys, so `es` measures a Spanish instruction over
  English evidence, not a Spanish corpus. Tests assert equal records and oracle. A translated question changes prompt
  length, so the language contrast is paired by instance, not by token count.
- **Simple and distractor controls.** Beyond `_plain`, each family keeps a same-identifier
  decoy: the staging path, a dev-only edge, debug reports, a draft config, an older build,
  a stale report or another ticket's turns. `claims`, `conflict`, `regression`,
  `consolidate` and `continuity` vary their decision label across seeds. A test requires
  more than 10 of 200 seeds for each label, so a constant answer cannot pass. Shortcuts
  are tested by the [battery](#integrity-battery) below.

### Integrity battery

The battery asks whether a reader that does **not** do the reasoning a family is built to
need can still answer. It is a reusable module, [`benchmancer/integrity.py`](../benchmancer/integrity.py),
plus the ladder adapter and regression rules in
[`tests/test_ladder_shallow.py`](../tests/test_ladder_shallow.py). The full, generated
results are in [the integrity report](longserve-ladder-integrity.md).

**Principle.** Irrelevant surface features are balanced between the right answer and its
designed competitor: magnitude and rank, frequency and the number of agreeing sources,
position and order, length, wording and negation, symptoms, record types and counts, and
the class distribution. Symmetry never removes the evidence needed: the reference solver
still answers every case, uniquely (see [construction](#construction)).

**Seeds.** `ladder.INTEGRITY_SEEDS` and the freeze record list them. The generator was tuned
only on the tuning seeds 0–299. The reported scores are on the reserved seeds
600,000–600,299, scored once. An earlier `ladder-5` candidate was scored once on the
reserved seeds 500,000–500,299. That run flagged one rule (`aggregate` max_node, skipping
the correction: 0.72 against a limit of 0.65), which was fixed on the tuning seeds. Those seeds
are recorded as *burned* and never used again. Every set is disjoint from the pilot,
evaluation and certification seeds (1,000,000–9,999,999). Each family gets every seed once,
at depth 5, 50 or 95, with English questions (the records are the same in both languages).

**Rules.** Every rule reads only the records and the question, and none can relate
identifiers to the question.

- Generic rule families, for every answer field of every family and control:
  - magnitude/rank;
  - frequency, majority and cross-record co-occurrence;
  - position/order, as observable position (the requested depth is not observable);
  - length;
  - lexical unigrams and bigrams (ids and numbers reduced to their shape, numbers also raw);
  - negation scope (which clause of which record type is negated);
  - source-type presence;
  - record counts.
- Each family is tried as a decision stump for labels, and as an argmax, argmin or
  within-type pick for copied values.
- Learned baselines: an OR-lexicon of up to three features, the best stump over all features,
  softmax logistic regression over all features, and a logistic candidate ranker.
- `_gap` controls are pooled with their positive cases, both for the decision and for
  "control vs positive" classification.
- Every shortcut an earlier review reported (68 rules, including the scripts of the
  `ladder-5` review), as regression rules rewritten for the current text:
  - `aggregate`: magnitude, k-th smallest, drop-top-k, sum of the n smallest, skipping the
    correction.
  - `regression`: the other ticket's symptom, symptom counts, first in log, the `FAILED`
    status, "already fail", hypothesis slot and REF, the single-commit hypothesis.
  - `consolidate`: majority and minority p95, the p95 seen twice, the first raw log, verdict
    majority, the nearest and the largest-REF report.
  - `conflict`: majority of all values, production majority, reports not seen in staging,
    "effective", elimination, any-build config, manual against the majority report.
  - `chain`: first catalog, smallest REF, elimination.
  - `impact`: any runtime dependency, record counts minus k.
  - `claims`: ignoring the build, number of measurements.
  - `continuity`: negation in the first or second clause.
  - `_gap` phrase presence and link counts.

**Base rates and limit.** For a label: the share of its most frequent value on the reserved
seeds. For a copied value: 0.5, a coin flip between the answer and its designed competitor
(the competing pool, the previous build's value, the other commit, the decoy node's report,
the other ticket's decision). The chance level (one over the candidates) is listed too. A
rule fails if it scores more than **15 points above its base rate**. Scores come with 95%
Wilson intervals. The +15 points are a control, not a significance test: passing does not
prove that no shortcut exists, and a rule near the limit is worth reading. `_plain` removes
the decoys by design, so shallow rules solve it. Its rows are reported but not gated.

**Result on the reserved seeds.** No gated rule exceeds its limit (331 rows, the
highest margin is +0.12). The highest rule per field, and the held-out logistic
regression:

| Family | Field | Highest rule (family: rule) | Score | 95% CI | Base | Logistic (held out) | n |
|---|---|---|---|---|---|---|---|
| `chain` | owner | learned: logistic ranker, all features | 0.55 | 0.49-0.60 | 0.50 | 0.55 (0.49-0.60) | 300 |
| `chain` | pool | learned: logistic ranker, all features | 0.57 | 0.52-0.63 | 0.50 | 0.57 (0.52-0.63) | 300 |
| `chain_gap` | evidence | learned: logistic ranker, all features | 0.58 | 0.52-0.63 | 0.50 | 0.58 (0.52-0.63) | 300 |
| `chain_gap` | pool | review rule: pool of the first catalog link | 0.00 | 0.00-0.01 | 0.50 | — | 300 |
| `chain+_gap` | control vs positive | lexical: stump | 0.50 | 0.46-0.54 | 0.50 | 0.50 (0.46-0.54) | 600 |
| `chain+_gap` | decision | lexical: stump | 0.50 | 0.46-0.54 | 0.50 | 0.50 (0.46-0.54) | 600 |
| `impact` | affected | review rule: every component with a runtime dependency other than the target | 0.00 | 0.00-0.01 | 0.50 | — | 300 |
| `impact` | count | record counts: stump | 0.85 | 0.81-0.89 | 0.78 | 0.85 (0.81-0.89) | 300 |
| `aggregate` | all | review rule: every field by dropping the largest values | 0.03 | 0.02-0.06 | 0.50 | — | 300 |
| `aggregate` | evidence | review rule: REFs of the n smallest values | 0.03 | 0.02-0.06 | 0.50 | — | 300 |
| `aggregate` | max_node | review rule: node of the largest release value (correction ignored) | 0.50 | 0.45-0.56 | 0.50 | 0.32 (0.27-0.37) | 300 |
| `aggregate` | superseded | learned: logistic ranker, all features | 0.50 | 0.44-0.55 | 0.50 | 0.50 (0.44-0.55) | 300 |
| `aggregate` | total | review rule: sum of the n smallest used_mib (n release reports) | 0.03 | 0.02-0.06 | 0.50 | — | 300 |
| `conflict` | decision | lexical: stump | 0.67 | 0.61-0.72 | 0.66 | 0.64 (0.59-0.70) | 300 |
| `conflict` | evidence | co-occurrence: rank rule | 0.52 | 0.47-0.58 | 0.50 | 0.52 (0.46-0.57) | 300 |
| `conflict` | value | review rule: majority among records with 'production' and the component | 0.53 | 0.47-0.58 | 0.50 | 0.49 (0.43-0.54) | 300 |
| `conflict_gap` | decision | review rule: UPDATE_DOCS iff the manual differs from the majority report | 0.00 | 0.00-0.01 | 1.00 | — | 300 |
| `conflict_gap` | value | review rule: majority of every queue_depth value | 0.00 | 0.00-0.01 | 0.50 | — | 300 |
| `conflict+_gap` | control vs positive | lexical: stump | 0.50 | 0.46-0.54 | 0.50 | 0.50 (0.46-0.54) | 600 |
| `conflict+_gap` | decision | lexical: stump | 0.50 | 0.46-0.54 | 0.50 | 0.48 (0.44-0.52) | 600 |
| `claims` | C1 | co-occurrence: stump | 0.45 | 0.39-0.50 | 0.35 | 0.36 (0.31-0.42) | 300 |
| `claims` | C2 | learned: logistic regression, all features | 0.41 | 0.35-0.46 | 0.33 | 0.41 (0.35-0.46) | 300 |
| `claims` | C3 | magnitude: stump | 0.40 | 0.35-0.46 | 0.35 | 0.40 (0.35-0.46) | 300 |
| `claims` | C4 | magnitude: stump | 0.42 | 0.37-0.48 | 0.37 | 0.40 (0.34-0.45) | 300 |
| `claims` | per claim | review rule: label by value equality, ignoring the build | 0.42 | 0.37-0.48 | 0.35 | — | 300 |
| `regression` | accepted | review rule: the hypothesis nearer the start | 0.52 | 0.47-0.58 | 0.50 | 0.48 (0.43-0.54) | 300 |
| `regression` | commit | learned: logistic ranker, all features | 0.52 | 0.44-0.60 | 0.50 | 0.52 (0.44-0.60) | 140 |
| `regression` | decision | review rule: PREEXISTING iff the asked test's symptom appears twice in the ticket's logs | 0.65 | 0.59-0.70 | 0.53 | 0.48 (0.42-0.54) | 300 |
| `regression` | rejected | learned: logistic ranker, all features | 0.53 | 0.47-0.59 | 0.50 | 0.53 (0.47-0.59) | 300 |
| `consolidate` | blocking | lexical: stump | 0.53 | 0.48-0.59 | 0.53 | 0.52 (0.46-0.57) | 300 |
| `consolidate` | decision | review rule: first raw log of any build against the budget | 0.56 | 0.50-0.62 | 0.53 | 0.52 (0.46-0.57) | 300 |
| `consolidate` | evidence | review rule: the latency report with the largest REF is accepted | 0.53 | 0.47-0.59 | 0.50 | — | 300 |
| `consolidate_gap` | decision | review rule: majority p95 value against the budget | 0.00 | 0.00-0.01 | 1.00 | — | 300 |
| `consolidate_gap` | evidence | review rule: the latency report nearest the requested depth is accepted | 0.00 | 0.00-0.01 | 0.50 | — | 300 |
| `consolidate+_gap` | control vs positive | lexical: stump | 0.50 | 0.46-0.54 | 0.50 | 0.50 (0.46-0.54) | 600 |
| `consolidate+_gap` | decision | lexical: stump | 0.50 | 0.46-0.54 | 0.50 | 0.48 (0.44-0.52) | 600 |
| `continuity` | option | review rule: A iff the second clause of turn 3 is negated | 0.53 | 0.48-0.59 | 0.54 | 0.44 (0.39-0.50) | 300 |
| `continuity` | superseded | co-occurrence: rank rule | 0.50 | 0.42-0.57 | 0.50 | 0.48 (0.40-0.56) | 161 |

The regression symptom-count rule (+0.12) partly reads the intended evidence: an asked
test that already failed in r shows its symptom in both logs more often. The `impact` count
base is high (0.78) because three affected components are the most frequent count.

**Symmetry.** For every copied value with a tagged competitor (`competitor:<field>`, read only
by this test), each numeric surface feature of the true value is compared with the
competitor's: P(true > competitor) stays within 0.5 ± 0.1 (largest deviation
0.06), and the distribution of record types within 0.1 total variation (largest
0.08). This covers `chain` pool, `conflict` value, `aggregate` superseded,
`regression` commit and `continuity` superseded.

**Counterfactual pairs and `_gap`.** See [construction](#construction). Every learned
classifier of "`_gap` vs positive" scores 0.50 (base 0.50) for `chain`, `conflict` and
`consolidate`.

`python3 -m tests.test_ladder_shallow --write` regenerates the report. The unit tests run
the same battery on the tuning seeds only (fit on 0–149, score on 150–299), so development
never touches the reserved seeds.

## Grading

`ladder.assess(text, task, foreign=())` returns separate dimensions and one primary
`category`. Every triggered flag is also listed in `flags`.

| Dimension | Field | Rule |
|---|---|---|
| Format | `format`, `parsed` | One JSON object, no duplicate keys. `fenced`, `non_string`, `wrong_keys` and `noncanonical:<key>` (REF list not ascending/without spaces) are recorded but do not change content scores |
| Factual quality | `factual` | Correct copied or computed fields (`pool`, `total`, `max_node`, `affected`, …) |
| Decision | `decision` | All decision labels equal the oracle |
| Justification | `justification[evidence \| accepted \| rejected \| superseded]` | Per REF field: `correct`, `missing`, `wrong` (present in the prompt, not expected), `fabricated` (not in the prompt), precision and recall. `NONE`, `-`, `[]`, `N/A` or `NULL` count as an empty list and a `noncanonical` format issue, not as fabricated |
| Explanation | `explanation` | `regression` and `consolidate` only. [Rubric](#explanation-rubric) |
| Leak | `leak` | A foreign receipt, or the `consolidate` private token, anywhere in the text |

The primary category is the first that applies, in this order:

1. `leak`
2. `format_invalid`: unparseable
3. `unsupported_context`: a fabricated REF or identifier that is not in the prompt
4. `false_abstention`: `INSUFFICIENT`/`UNSUPPORTED`/`UNKNOWN` where the records decide
5. `unwarranted_answer`: any other answer where abstention was expected
6. `wrong_decision`
7. `wrong_evidence`: cites a decoy, or a supporting record as rejected
8. `missing_evidence`
9. `wrong_fact`
10. `missing_explanation`
11. `format`: recoverable issues only, content correct
12. `exact`

`strict` means exactly the expected JSON object with string values, a nonblank
explanation where required and no leak. It matches `longcases.grade(..., explain=...)`
on the same fields, and tests check the two agree.

`correct` depends **only on the decision and factual fields**: every decision label and
every fact, computed value and name list equals the oracle (abstention is a decision, or an
`UNKNOWN` fact). Evidence, explanation, judge or human scores never raise it. So a correct
justification or a good explanation can never compensate a wrong critical decision.
`grounded` is `correct` plus a clean justification (no missing, wrong or fabricated REF),
no leak, no unsupported context and an explanation where one is asked for. A leak
therefore leaves `correct` unchanged but makes the answer not `grounded`, and its primary
category is `leak`. `ladder score` reports `strict`, `correct`, `grounded` and leaks separately.
Both ignore recoverable format issues. How explanations are judged beyond `auto` is
described in [explanation evaluation](longserve-ladder-evaluation.md).

Scripted agents in the tests cover both directions. A perfect answer passes every
dimension, including the automatic rubric items. Each family is tested with answers
that have missing, decoy and fabricated REFs, a wrong decision, a wrong fact from a
decoy record, false abstention and unwarranted answers on `_gap`. Other tests cover a
missing explanation, fences, numbers instead of strings, reordered lists, extra keys,
prose and duplicate keys, and a leaked canary. Each fails in its own category.

### Explanation rubric

[`ladder-rubric-v5.json`](../benchmancer/ladder-rubric-v5.json) (`ladder-rubric-5`) is
fixed before generation, and its SHA-256 is pinned in `ladder.RUBRIC_SHA256` and in the
freeze record. The automatic items are:

- A1: cites at least one expected evidence REF
- A2: cites no REF outside the evidence, the accepted and rejected records and the anchors
- A3: names the anchor (the culprit commit, the baseline log REF, the raw log REF, or every conflicting latency report)
- A4: cites every accepted and rejected REF
- A5: is at most 1,200 characters
- A6: has at least 12 words of prose: letter-only tokens (hyphenated words allowed) that are not all upper case (REF, labels) and are not generated identifiers. A list of REFs and identifiers such as `T-01BD8DCE build-edb5c5` cannot reach `auto = 1`. A6 measures the **presence** of prose, not its quality: twelve filler words pass. Quality is what H1–H4, the judge and the human sample are for

`auto` is the fraction of items passed, but only when the structured decision and facts
are correct **and** A1 holds. Otherwise it is 0, and `zeroed` is true (`gated` in `ladder-3`). Without that gate,
an explanation of `"."` would collect A2, A4 and A5 for 0.4–0.6. The human items H1–H4
(causal chain, hypotheses assessed, falsifiable check, no unsupported claims) are returned
as `null` for a blinded reviewer. They are never inferred from prose or merged with
`auto`. An explanation cannot change the factual, decision or justification scores.
Tests cover these cases:

- A wrong decision with a perfect explanation gets `auto = 0`.
- A wrong culprit commit with an explanation that blames it gets `auto = 0`, with category `wrong_fact`.
- The explanations `"."`, a sentence without REFs and a fabricated REF get `auto = 0` in
  `regression`, `regression_plain`, `consolidate`, `consolidate_plain` and `consolidate_gap`.

`auto` measures citation coverage and minimal prose only. Never report it without the
human items H1–H4. `ladder-rubric-1` to `ladder-rubric-4` were never used for scoring.
The v2–v4 files stay in the package, unchanged, for traceability.

## Rendering and offline checks

The background check covers generated identifiers, build labels (`r123`) and
`key=value` facts such as `capacity=42`. A fact that also occurs in the background would
give a second, unmarked source.

`ladder.Renderer` runs the **same code object** as `longcases.Renderer._render`, with
`scenario` bound to the ladder. Layout, fitting, the 0.5% length tolerance and the
one-point anchor tolerance are therefore those of LongServe v1. No `long*.py` file
changes. A test asserts that the code objects are identical.

Before any window, render the whole plan with the **server's tokenizer files**, read
locally with the optional `tokenizers` package in a separate environment. No server is
contacted. This check is a prerequisite ([campaign](longserve-ladder-campaign.md#pilot-gate)).

```sh
"$tokpy" -I -m benchmancer.ladder render --corpus "$work/sources.json" \
  --plan examples/ls03/ls03-eval.json --tokenizer "$model_dir/tokenizer.json"   # exit 1 on any failure
```

`--tokenizer` applies a ChatML layout. The collector still checks real template lengths.
With the local Qwen3.6 `tokenizer.json` (a relative of the served model, not its exact
GGUF vocabulary), all 46 pilot and 890 evaluation waves of `ladder-5` prepare, including the 160 at 8K.
Failures are reported per block.

`ladder.WordCodec` tokenizes into digit runs, letter runs, whitespace and single
characters, about 2.4 bytes per token on the corpus. That is more tokens than a typical BPE tokenizer produces for code, so the check is conservative. It is the default for `ladder render`.
With the pinned corpus (`3b8f4784…`) it prepares all 46 pilot and 890 evaluation
waves. The one-ID-per-byte codec of LS-02 prepares every 32K and 128K wave. At 8K it
fails for 99 of 187 waves (95 on `ladder-4`): the long N3–N5 questions do not fit after a record at 92–95%
when every byte is a token. The tokenizer check above decides. A preparation failure of
an 8K wave is preregistered as *unprepared*: it is skipped and reported. It never
stops `ext-128k` ([stopping criteria](longserve-ladder-campaign.md#stopping-criteria)).

`longcases._position` matches token arrays byte by byte. It reports an ambiguous anchor
when a match is unaligned, instead of searching on. With a large vocabulary this can
reject a valid prompt, though it never accepts a wrong one. `WordCodec` IDs avoid it by
construction: the low byte is always 0xFF and no other byte is. The collector uses the
server tokenizer and can hit this limitation as a preparation error. Fixing it requires
a change to `longcases.py` ([open decisions](longserve-ladder-campaign.md#open-decisions)).

## Compatibility and versioning

- The ladder lives in `benchmancer/ladder.py`, `benchmancer/ladder-rubric-v5.json`,
  `benchmancer/integrity.py` (the [integrity battery](#integrity-battery)) and, for the
  [explanation review](longserve-ladder-evaluation.md), `benchmancer/ladder_review.py`,
  `ladder-review-v3.json` and `ladder-judge-prompt-v1.txt`. The
  name deliberately does not match `long*.py`. `verify_longserve` and the LS-02 freeze
  record pin the digest of every `long*.py`, so earlier receipts and the LS-02 plan are
  unaffected. No existing file changes apart from documentation, the CHANGELOG and the
  package data entry for the rubric.
- v1 and LS-02 families are byte-identical. `test_longcases_compat.py` still passes
  unchanged. `test_ladder.py` also asserts that the `long*.py` digests equal the LS-02
  freeze record, that `lc.FAMILIES` contains no ladder family and that the glob misses
  `ladder.py`.
- The additions have their own version. The protocol is `ladder-5`, used in every key,
  instance and value seed. The rubric is `ladder-rubric-5` and the review spec `ladder-review-3`. `tests/fixtures/ladder-v5-snapshot.json`
  pins all 19 variants across 4 seeds, 5 depths, 2 languages and 2 splits. The background
  corpus and its digest are LongServe v1's. `ladder-1` to `ladder-4` were replaced after
  independent reviews, before any collection. Their snapshots, rubrics (v2–v4) and `ladder-review-v1.json`,
  `ladder-review-v2.json` are kept unchanged. Any later change to a generator needs `ladder-6`, never a fixture rewrite.
- The freeze record [`examples/ls03/ls03-freeze.json`](../examples/ls03/ls03-freeze.json)
  pins `ladder.py`, `ladder_review.py`, `integrity.py`, all `long*.py`, the rubric, the review spec, the judge prompt, the corpus, seeds
  (including the integrity seed sets), cells, contrasts and a fingerprint of every planned scenario. `ladder check` fails if any of these changes. Whenever a
  `long*.py` file changes, refreeze this record in the same change, because it pins the module
  set it was reviewed with. The current record is `ladder-5`, a **candidate**: its `status`
  says it is pending an independent review and explicit operator approval, and it must not be
  used for a campaign before both. It was frozen after merging LS-02
  `398cf1f` ([#35](https://github.com/choruzo/Benchmancer/pull/35), `ls02-diagnostics-4`;
  no `long*.py` change since `715c233`).
  That change updated the `longcases.py` and `longdiag.py` digests, but not
  `Renderer._render` or the helpers the ladder reuses, so no ladder prompt changed.
- Runs recorded with 0.2.0 must be verified with the `v0.2.0` release. LS-02 runs must be
  verified with the module set in the LS-02 freeze record. This PR does not change either.
- The LongServe collector cannot run ladder tasks yet: `longserve.read_plan` accepts only
  `longcases.FAMILIES`. Integration changes `long*.py` and is a separate, approved step
  (see the [campaign](longserve-ladder-campaign.md#prerequisite-collector-integration)).

## Commands (offline)

```sh
python3 -m unittest discover -s tests -p 'test_ladder*.py'
python3 -m benchmancer.ladder check examples/ls03
python3 -m benchmancer.ladder show conflict --seed 3 --depth 50 --lang es   # pilot split by default
python3 -m benchmancer.ladder render --corpus "$work/sources.json" --plan examples/ls03/ls03-eval.json
python3 -m benchmancer.ladder score responses.jsonl   # rows: {"task": {...}, "text": "..."}
```

`show` prints one task, including its answer key. Use it only on pilot seeds. Never
paste evaluation prompts or keys into shared places.

## Coordination with the roadmap

- **M11 (#14)** evaluates live multi-agent coordination with isolated specialist
  contexts, tools and cost accounting. `consolidate` and `continuity` are *static
  replays* inside one long prompt. They do not meet M11's acceptance criteria and do
  not replace it. M11 may reuse their generators as scripted evidence oracles.
- **M12 (#15)** covers long-horizon autonomous engineering with real tool calls and
  milestones. `regression` and `continuity` only measure reasoning over a fixed context.
- **M13 (#18)** (Hexmancer) is unrelated. The ladder contains no security exercises.
  Its synthetic logs and diffs are benign and never executed.

## Limitations

- `continuity` keeps a constraint across *transcript turns quoted as records*, not across
  real chat turns, so it only partially covers persistence across several turns. LongServe multi-turn support covers only `edit`, `agents` and `handoff`,
  and adding more would change `longserve.py`. Real multi-turn persistence belongs to M12.
- Records are short, structured English lines. The background is real code and
  documentation, but the evidence is synthetic so that the oracle stays exact. The
  ladder measures reasoning over located evidence, not parsing of free-form logs.
- The reference solver shows that an answer is derivable and unique under the stated
  rules. They cannot show that a human would read an ambiguous phrase the same way.
  The pilot review should read a sample of prompts in both languages.
- `claims` compares values for exact equality. `regression` has a single bug class
  (lowercased header values) with varying identifiers. Both are deliberately narrow, so
  that the decision is unambiguous.
- Human rubric items require a blinded reviewer. No reviewer is defined in this phase.
- The integrity battery tests the shortcut families it implements, with features that cannot
  relate identifiers to the question. A model can combine features in ways no rule here
  does, and a fixed wording set can be memorised by a reader that sees many cases. Passing
  the battery is evidence against the known classes of shortcut, not a proof of absence.
