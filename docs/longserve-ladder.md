# LS-03: evidence-grounded task ladder (offline)

[LongServe](longserve.md) · [Cases](longserve-cases.md) · [LS-02 diagnostics](longserve-diagnostics.md) · [Proposed campaign](longserve-ladder-campaign.md) · [Module](../benchmancer/ladder.py) · [Rubric](../benchmancer/ladder-rubric-v4.json) · [Explanation evaluation and certification](longserve-ladder-evaluation.md)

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
| `chain` | N2 | 3 links: production manifest → profile catalog → pool registry. Also a staging path for the same service (3 records) and an orphan pool | `decision`, `pool`, `owner`, `evidence` | `RESOLVED`, `INSUFFICIENT` | `join` has one hop and no competing path that shares the queried identifier |
| `impact` | N2 | 8 component records: 2–3 transitive dependents (with an optional branch when there are 2), an unrelated two-hop chain to the leaf, the leaf, and two decoys with a dev-only and a removed edge to the target. The last affected component also declares a dev-only edge. "Has any runtime dependency" therefore never gives the answer ([battery](#shallow-rule-battery)) | `affected`, `count`, `evidence` | — | No family has a graph |
| `aggregate` | N2 | 4 release node reports, 1 correction and 2 debug reports | `total`, `max_node`, `evidence`, `superseded` | — | `join` has one subtraction and `multi*` has no arithmetic. The corrected node's old value is always above the true maximum, so skipping the correction changes both answers |
| `conflict` | N3 | Runtime dump, deployed config, the manual, two reports from different roles, a staging dump and config (and in a third of the seeds a staging load test) with a competing value, a draft config and another component's dump | `value`, `decision`, `evidence`, `accepted`, `rejected` | `UPDATE_DOCS`, `DOCS_OK`, `INSUFFICIENT` | `manual`/`code` never make documentation disagree with runtime evidence and have no abstention. The manual is right in one third of the seeds. Zero, one or two reports are right, so a report cannot be rejected by its role alone. Wrong reports repeat the staging value, so counting `queue_depth` values does not find the production one |
| `claims` | N3 | A summary with 4 claims, plus measurements of the same build or of an older build | `C1`–`C4`, `evidence` | `SUPPORTED`, `CONTRADICTED`, `UNSUPPORTED` | No oracle distinguishes a contradicted claim from an unsupported one. Each summary has at least one claim of each label |
| `regression` | N4 | CI logs of r and r+1 with the test order shuffled per log, three commit diffs, a manual line, two hypotheses from different roles and another ticket's CI log (the distractor). Both failing tests show an `expected 'X', got 'x'` symptom with the same three status wordings | `decision`, `commit`, `evidence`, `accepted`, `rejected`, `explanation` | `REGRESSION`, `PREEXISTING` | `diagnose` has no logs, no regression and no scored hypothesis. The asked test is a regression in half the seeds and already failed in r in the other half. In both classes one hypothesis says the test was already failing (naming the two other commits) and one blames the lowercasing commit, each in three wordings and random order, so neither the phrasing nor the commits named decide. Test states have three phrasings each (`PASSED`/`ok`/`passed in`, `FAILED`/`ERROR`/`broken`) |
| `consolidate` | N5 | A raw benchmark log, four current specialist reports (the performance and SRE reports contradict each other), a stale report and a private note | `decision`, `blocking`, `evidence`, `rejected`, `explanation` | `RELEASE`, `BLOCK`, `INSUFFICIENT` | `agents`/`handoff` never consolidate. Also tests that a private token is not forwarded |
| `continuity` | N5 | Turns 1–5 of one session: a constraint at turn 1, a standing decision, new evidence and two proposals. Two turns of another ticket are the decoys | `option`, `superseded`, `evidence`, `rejected` | `A`, `B`, `C` | `edit` swaps a value. Here the new evidence either invalidates the standing decision (→ `C`) or confirms it (→ `A`, `superseded=NONE`), in six paired wordings each. A pair uses the same words and differs only in where a negation sits, so no small lexicon separates the classes. `B` always breaks the turn-1 constraint. `rejected` holds every decision or proposal not adopted |

Every family and control is generated for both split values and both languages.
The families are `chain`, `impact`, `aggregate`, `conflict`, `claims`,
`regression`, `consolidate`, `continuity`, each base with `_plain`, and `_gap` for
`chain`, `conflict` and `consolidate`: 19 variants in total.

## Construction

- **Stable identity.** `Task(family, seed, depth, lang, split)` has a protocol-qualified
  `key`. Its `instance` is shared by both languages and all controls of the same base, seed,
  depth and split, and seeds every random choice (`random.Random("ladder-4/<instance>")`).
  `salt` selects the background order from the pinned corpus, as in LongServe v1.
  `split` is part of the instance, so pilot and evaluation tasks share no values, REFs or
  background files (the corpus splits files by digest).
- **World first.** Each generator builds structured entities (graph, values, verdicts,
  turns) and computes the answer key from them. The records are then written from the same
  entities. The oracle never parses rendered text. `tests/test_ladder.py` has separate
  *text-only* solvers that see only `(prefix, records, question)`. For 60 seeds × 3 depths
  × 19 variants (3,420 tasks, mixed languages and splits), their answers equal the oracle.
  That shows each answer can be derived from the prompt and is unique under the stated rules.
- **Exact references.** REFs are 9-digit numbers drawn per instance. Expected evidence is
  a set of REFs, written ascending and comma-separated. `_validate` rejects any answer key
  that cites a record missing from the prompt, fact values not present as a whole token in
  the records, answers or REFs leaked in the question, duplicate records and records
  containing a REF marker. The renderer rejects any generated identifier that also occurs
  in the background. `longcases` already rejects ambiguous or mispositioned REF anchors.
- **Positions.** The primary record sits at `depth` in the base and in every control. It is
  always decisive and never removed by a control: the production manifest link (`chain`),
  the first dependent (`impact`), the correction (`aggregate`), the manual (`conflict`), the
  summary (`claims`), the baseline CI log (`regression`), the performance report
  (`consolidate`) and the turn-1 constraint (`continuity`). `world()` rejects a task with no
  record at its depth. The others fill
  slots at least 5 points away (8, 16, 24, 32, 40, 60, 68, 76, 84, 92; ten since `ladder-4`, because `conflict` and `regression` have up to 10 records), in a per-instance shuffled
  order. This varies the relative order of evidence and decoys across seeds.
- **Paired controls.** `_plain` removes only records tagged `distractor`. Its records, REFs,
  positions and oracle are otherwise those of the base, so the difference is the
  distractor effect. `_gap` removes the decisive records: the second chain link, the
  production dump and config, or the raw log. The question states what each field holds
  when the answer is to abstain. `chain_gap` keeps two unlinked pools, so the missing
  link cannot be inferred by elimination. Its oracle is the abstention
  (`INSUFFICIENT`/`UNKNOWN`), computed explicitly by the generator. The text-only solver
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
  more than 10 of 200 seeds for each label, so a constant answer cannot pass. Shallow rules
  are tested by the [battery](#shallow-rule-battery) below.

### Shallow-rule battery

[`tests/test_ladder_shallow.py`](../tests/test_ladder_shallow.py) applies every known shallow
rule to 300 seeds of each base family and its `_plain` control at depth 50. It fails if any
rule scores more than **15 points above its base rate**. The rules read only the records
and the question:

- **Lexicon:** the best OR-lexicon of up to three words for one label, fitted on 150 seeds
  and scored on the other 150. It is tried on two views: all records, and only the
  hypotheses and reports, which catches hypothesis phrasing.
- **Majority, first, last:** for each copied value (pool, owner, max node, value, commit,
  superseded decision), the same-shaped candidate mentioned most often (ties go to the first
  mention), mentioned first, or mentioned last in prompt order.
- **Family rules:**
  - `regression`: the asked test being first in its CI log, and its r+1 status starting with `FAILED`.
  - Rejecting every hypothesis or report.
  - "Any runtime dependency" in `impact`.
  - The maximum without the correction in `aggregate`.

**Base rate:** for a decision, the share of its most frequent label. For a copied value,
the reference is a coin flip (0.5) between the answer and its designed competitor: the
staging pool, the staging value, another commit, a decoy node or decision. `_plain`
controls have no competitor, so their base rate is the chance level. The chance level
(one over the number of candidates) is listed too. `python3 -m tests.test_ladder_shallow`
prints this table.

On `ladder-3` the battery finds the problems the independent review reported. On
`ladder-4` no rule exceeds its limit:

| Family | Rule | `ladder-3` | `ladder-4` | Base rate (`ladder-4`) |
|---|---|---|---|---|
| `regression`, `regression_plain` | decision: lexicon, all records or hypotheses ("was already failing") | 1.00 | 0.51 | 0.51 |
| `regression`, `regression_plain` | decision: r+1 status starts with `FAILED` | 0.88 | 0.53 | 0.54 |
| `conflict` | value: majority of `queue_depth` values | 0.96 | 0.40 | 0.50 |
| `conflict_plain` | value: majority / first / last | 0.96 / 0.73 / 0.74 | 0.40 / 0.47 / 0.41 | 0.50 |
| `continuity`, `continuity_plain` | option: lexicon (`cannot`, `removed`, `nothing`) | 1.00 | 0.49 / 0.47 | 0.50 |

Full `ladder-4` results (decision lexicons are scored on the 150 held-out seeds):

| Family | Rule | Score | Base rate | Chance | Seeds |
|---|---|---|---|---|---|
| `chain` | pool: majority | 0.52 | 0.50 | 0.33 | 300 |
| `chain` | pool: first mentioned | 0.43 | 0.50 | 0.33 | 300 |
| `chain` | pool: last mentioned | 0.32 | 0.50 | 0.33 | 300 |
| `chain` | owner: majority | 0.39 | 0.50 | 0.33 | 300 |
| `chain` | owner: first mentioned | 0.39 | 0.50 | 0.33 | 300 |
| `chain` | owner: last mentioned | 0.31 | 0.50 | 0.33 | 300 |
| `chain_plain` | pool: majority | 1.00 | 1.00 | 1.00 | 300 |
| `chain_plain` | pool: first mentioned | 1.00 | 1.00 | 1.00 | 300 |
| `chain_plain` | pool: last mentioned | 1.00 | 1.00 | 1.00 | 300 |
| `chain_plain` | owner: majority | 1.00 | 1.00 | 1.00 | 300 |
| `chain_plain` | owner: first mentioned | 1.00 | 1.00 | 1.00 | 300 |
| `chain_plain` | owner: last mentioned | 1.00 | 1.00 | 1.00 | 300 |
| `impact` | affected: any runtime dependency | 0.00 | 0.50 | 0.50 | 300 |
| `impact_plain` | affected: any runtime dependency | 0.00 | 0.50 | 0.50 | 300 |
| `aggregate` | max_node: majority | 0.00 | 0.50 | 0.25 | 300 |
| `aggregate` | max_node: first mentioned | 0.28 | 0.50 | 0.25 | 300 |
| `aggregate` | max_node: last mentioned | 0.27 | 0.50 | 0.25 | 300 |
| `aggregate` | max_node: maximum without the correction | 0.00 | 0.50 | 0.50 | 300 |
| `aggregate_plain` | max_node: majority | 0.00 | 0.50 | 0.25 | 300 |
| `aggregate_plain` | max_node: first mentioned | 0.25 | 0.50 | 0.25 | 300 |
| `aggregate_plain` | max_node: last mentioned | 0.27 | 0.50 | 0.25 | 300 |
| `aggregate_plain` | max_node: maximum without the correction | 0.00 | 0.50 | 0.50 | 300 |
| `conflict` | value: majority | 0.40 | 0.50 | 0.23 | 300 |
| `conflict` | value: first mentioned | 0.34 | 0.50 | 0.23 | 300 |
| `conflict` | value: last mentioned | 0.32 | 0.50 | 0.23 | 300 |
| `conflict` | decision: lexicon ≤3 words, all records | 0.71 | 0.71 | 0.50 | 150 |
| `conflict` | decision: lexicon ≤3 words, hypotheses and reports | 0.71 | 0.71 | 0.50 | 150 |
| `conflict` | rejected: every hypothesis or report | 0.09 | 0.50 | 0.50 | 300 |
| `conflict_plain` | value: majority | 0.40 | 0.50 | 0.44 | 300 |
| `conflict_plain` | value: first mentioned | 0.47 | 0.50 | 0.44 | 300 |
| `conflict_plain` | value: last mentioned | 0.41 | 0.50 | 0.44 | 300 |
| `conflict_plain` | decision: lexicon ≤3 words, all records | 0.71 | 0.71 | 0.50 | 150 |
| `conflict_plain` | decision: lexicon ≤3 words, hypotheses and reports | 0.71 | 0.71 | 0.50 | 150 |
| `conflict_plain` | rejected: every hypothesis or report | 0.09 | 0.50 | 0.50 | 300 |
| `claims` | C1: lexicon ≤3 words, all records | 0.25 | 0.39 | 0.33 | 150 |
| `claims` | C2: lexicon ≤3 words, all records | 0.34 | 0.36 | 0.33 | 150 |
| `claims` | C3: lexicon ≤3 words, all records | 0.31 | 0.39 | 0.33 | 150 |
| `claims` | C4: lexicon ≤3 words, all records | 0.33 | 0.35 | 0.33 | 150 |
| `claims_plain` | C1: lexicon ≤3 words, all records | 0.25 | 0.39 | 0.33 | 150 |
| `claims_plain` | C2: lexicon ≤3 words, all records | 0.34 | 0.36 | 0.33 | 150 |
| `claims_plain` | C3: lexicon ≤3 words, all records | 0.31 | 0.39 | 0.33 | 150 |
| `claims_plain` | C4: lexicon ≤3 words, all records | 0.33 | 0.35 | 0.33 | 150 |
| `regression` | decision: lexicon ≤3 words, all records | 0.51 | 0.51 | 0.50 | 150 |
| `regression` | decision: lexicon ≤3 words, hypotheses and reports | 0.51 | 0.51 | 0.50 | 150 |
| `regression` | commit: majority | 0.41 | 0.50 | 0.33 | 138 |
| `regression` | commit: first mentioned | 0.41 | 0.50 | 0.33 | 138 |
| `regression` | commit: last mentioned | 0.38 | 0.50 | 0.33 | 138 |
| `regression` | decision: asked test first in its log | 0.50 | 0.54 | 0.50 | 300 |
| `regression` | decision: r+1 status starts with FAILED | 0.53 | 0.54 | 0.50 | 300 |
| `regression` | rejected: every hypothesis or report | 0.00 | 0.50 | 0.50 | 300 |
| `regression_plain` | decision: lexicon ≤3 words, all records | 0.51 | 0.51 | 0.50 | 150 |
| `regression_plain` | decision: lexicon ≤3 words, hypotheses and reports | 0.51 | 0.51 | 0.50 | 150 |
| `regression_plain` | commit: majority | 0.41 | 0.50 | 0.33 | 138 |
| `regression_plain` | commit: first mentioned | 0.41 | 0.50 | 0.33 | 138 |
| `regression_plain` | commit: last mentioned | 0.38 | 0.50 | 0.33 | 138 |
| `regression_plain` | decision: asked test first in its log | 0.50 | 0.54 | 0.50 | 300 |
| `regression_plain` | decision: r+1 status starts with FAILED | 0.53 | 0.54 | 0.50 | 300 |
| `regression_plain` | rejected: every hypothesis or report | 0.00 | 0.50 | 0.50 | 300 |
| `consolidate` | decision: lexicon ≤3 words, all records | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate` | decision: lexicon ≤3 words, hypotheses and reports | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate` | blocking: lexicon ≤3 words, all records | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate` | blocking: lexicon ≤3 words, hypotheses and reports | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate_plain` | decision: lexicon ≤3 words, all records | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate_plain` | decision: lexicon ≤3 words, hypotheses and reports | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate_plain` | blocking: lexicon ≤3 words, all records | 0.49 | 0.50 | 0.50 | 150 |
| `consolidate_plain` | blocking: lexicon ≤3 words, hypotheses and reports | 0.49 | 0.50 | 0.50 | 150 |
| `continuity` | option: lexicon ≤3 words, all records | 0.49 | 0.50 | 0.50 | 150 |
| `continuity` | superseded: majority | 0.52 | 0.50 | 0.50 | 153 |
| `continuity` | superseded: first mentioned | 0.52 | 0.50 | 0.50 | 153 |
| `continuity` | superseded: last mentioned | 0.48 | 0.50 | 0.50 | 153 |
| `continuity_plain` | option: lexicon ≤3 words, all records | 0.47 | 0.50 | 0.50 | 150 |
| `continuity_plain` | superseded: majority | 1.00 | 1.00 | 1.00 | 153 |
| `continuity_plain` | superseded: first mentioned | 1.00 | 1.00 | 1.00 | 153 |
| `continuity_plain` | superseded: last mentioned | 1.00 | 1.00 | 1.00 | 153 |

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

[`ladder-rubric-v4.json`](../benchmancer/ladder-rubric-v4.json) (`ladder-rubric-4`) is
fixed before generation, and its SHA-256 is pinned in `ladder.RUBRIC_SHA256` and in the
freeze record. The automatic items are:

- A1: cites at least one expected evidence REF
- A2: cites no REF outside the evidence, the accepted and rejected records and the anchors
- A3: names the anchor (the culprit commit, the baseline log REF, the raw log REF, or both conflicting reports)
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
human items H1–H4. `ladder-rubric-1` and `ladder-rubric-2` were never used for scoring.
The v2 file stays in the package, unchanged, for traceability.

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
GGUF vocabulary), all 46 pilot and 890 evaluation waves prepare, including the 160 at 8K.
Failures are reported per block.

`ladder.WordCodec` tokenizes into digit runs, letter runs, whitespace and single
characters, about 2.4 bytes per token on the corpus. That is more tokens than a typical BPE tokenizer produces for code, so the check is conservative. It is the default for `ladder render`.
With the pinned corpus (`3b8f4784…`) it prepares all 46 pilot and 890 evaluation
waves. The one-ID-per-byte codec of LS-02 prepares every 32K and 128K wave. At 8K it
fails for 95 of 187 waves: the long N3–N5 questions do not fit after a record at 92–95%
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

- The ladder lives in `benchmancer/ladder.py`, `benchmancer/ladder-rubric-v4.json` and, for the
  [explanation review](longserve-ladder-evaluation.md), `benchmancer/ladder_review.py`,
  `ladder-review-v2.json` and `ladder-judge-prompt-v1.txt`. The
  name deliberately does not match `long*.py`. `verify_longserve` and the LS-02 freeze
  record pin the digest of every `long*.py`, so earlier receipts and the LS-02 plan are
  unaffected. No existing file changes apart from documentation, the CHANGELOG and the
  package data entry for the rubric.
- v1 and LS-02 families are byte-identical. `test_longcases_compat.py` still passes
  unchanged. `test_ladder.py` also asserts that the `long*.py` digests equal the LS-02
  freeze record, that `lc.FAMILIES` contains no ladder family and that the glob misses
  `ladder.py`.
- The additions have their own version. The protocol is `ladder-4`, used in every key,
  instance and value seed. The rubric is `ladder-rubric-4` and the review spec `ladder-review-2`. `tests/fixtures/ladder-v4-snapshot.json`
  pins all 19 variants across 4 seeds, 5 depths, 2 languages and 2 splits. The background
  corpus and its digest are LongServe v1's. `ladder-1`, `ladder-2` and `ladder-3` were replaced after
  independent reviews, before any collection. Their snapshots, rubrics (v2, v3) and `ladder-review-v1.json`
  are kept unchanged. Any later change to a generator needs `ladder-5`, never a fixture rewrite.
- The freeze record [`examples/ls03/ls03-freeze.json`](../examples/ls03/ls03-freeze.json)
  pins `ladder.py`, `ladder_review.py`, all `long*.py`, the rubric, the review spec, the judge prompt, the corpus, seeds, cells, contrasts and a
  fingerprint of every planned scenario. `ladder check` fails if any of these changes. Whenever a
  `long*.py` file changes, refreeze this record in the same change, because it pins the module
  set it was reviewed with. The current record is `ladder-4`, frozen after merging LS-02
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
- The text-only solvers show that an answer is derivable and unique under the stated
  rules. They cannot show that a human would read an ambiguous phrase the same way.
  The pilot review should read a sample of prompts in both languages.
- `claims` compares values for exact equality. `regression` has a single bug class
  (lowercased header values) with varying identifiers. Both are deliberately narrow, so
  that the decision is unambiguous.
- Human rubric items require a blinded reviewer. No reviewer is defined in this phase.
