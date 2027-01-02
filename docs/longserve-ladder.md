# LS-03: evidence-grounded task ladder (offline)

[LongServe](longserve.md) · [Cases](longserve-cases.md) · [LS-02 diagnostics](longserve-diagnostics.md) · [Proposed campaign](longserve-ladder-campaign.md) · [Module](../benchmancer/ladder.py) · [Rubric](../benchmancer/ladder-rubric-v6.json) · [Explanation evaluation and certification](longserve-ladder-evaluation.md) · [Integrity report](longserve-ladder-integrity.md)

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
| `chain` | N2 | 3 links: production manifest → profile catalog → pool registry. Also a staging path for the same service, a canary and a development manifest whose profiles have no link, and two orphan pools | `decision`, `pool`, `owner`, `evidence` | `RESOLVED`, `INSUFFICIENT` | `join` has one hop and no competing path that shares the queried identifier. The record at the requested depth is always the production manifest, which the question names anyway, so its observable position gives neither the pool nor the owner (`ladder-5` put the pool's registry entry there half of the time). `_gap` links the canary profile to an orphan pool instead of the production link, so both variants have two unlinked manifests and two unlinked pools |
| `impact` | N2 | 7–10 component records: 2–3 transitive dependents (with an optional branch when there are 2), an unrelated chain to the leaf, the leaf, and two decoys with a dev-only and a removed edge to the target. The last affected component also declares a dev-only edge. The unrelated chain has one more hop when two components are affected than when three are, so the number of records has the same distribution for both counts | `affected`, `count`, `evidence` | — | No family has a graph |
| `aggregate` | N2 | 3 release node reports, the correction of one, 3 debug reports (one per node) and a correction of a debug report | `total`, `max_node`, `evidence`, `superseded` | — | `join` has one subtraction and `multi*` has no arithmetic. All values are drawn from the same range. The corrected node and a decoy node are each named by a correction and a debug report, so co-occurrence does not find the superseded report. Three partial readings (skip the correction; also apply the debug report's correction; take the largest value over the release reports and both corrections) are each right about `max_node` with probability 1/2. If the first two are right the third is, and if both are wrong so is the third, so one of the six possible outcomes is drawn uniformly and the values are redrawn deterministically until all three readings agree with it. In `ladder-6` the third reading was not controlled and scored about +0.077 at every depth, a structural effect (review M1) |
| `conflict` | N3 | Four dumps or configs over (environment, build, component), the previous production build's record of the component, a staging record of the asked build and component, the manual, two reports from different roles and a draft config | `value`, `decision`, `evidence`, `accepted`, `rejected` | `UPDATE_DOCS`, `DOCS_OK`, `INSUFFICIENT` | `manual`/`code` never make documentation disagree with runtime evidence and have no abstention. The production value and the previous build's value are each stated by one record of the same type and by 0–2 reports (split symmetrically), and the manual matches either one in a third of the seeds. The four sources are a half fraction of the 2×2×2 design: the base shows the even half, which holds the decisive (production, asked build, asked component) record, and `_gap` the odd half, each record replaced at its position by the one that differs in one attribute and keeps its value and kind. Every environment, build and component occurs twice and every pair of them once in both, so only the triple the question asks for separates them |
| `claims` | N3 | A summary with 4 claims and two measurements per metric, of the same build or of older builds | `C1`–`C4`, `evidence` | `SUPPORTED`, `CONTRADICTED`, `UNSUPPORTED` | No oracle distinguishes a contradicted claim from an unsupported one. Each summary has exactly one unsupported claim and at least one of each other label, so the summary's build always has three measurements (in `ladder-6` a second unsupported claim left it two, and that count told the duplicated label; review M2). Exactly one of a metric's two measurements states the claimed value whatever the label (the build's for a supported claim, another build's otherwise), and the other builds are drawn among two older ones, so counting values or builds carries nothing about the label |
| `regression` | N4 | CI logs of r and r+1 with the test order shuffled per log, three commit diffs (two header changes, one harmless), a manual line, two hypotheses from different roles and another ticket's CI log of r or r+1 | `decision`, `commit`, `evidence`, `accepted`, `rejected`, `explanation` | `REGRESSION`, `PREEXISTING` | `diagnose` has no logs, no regression and no scored hypothesis. The asked test is a regression in half the seeds and already failed in r in the other half. Two commits of the range break header values, one by lowercasing them and one by replacing dashes; the failure's symptom (`expected 'X-Id', got 'x-id'` or `got 'X_Id'`) tells which one is the culprit, so no fixed diff text names it. One hypothesis says the test was already failing and one blames a commit; each names one of the two header changes at random, so the commit a hypothesis names is not the culprit (a blame of the wrong change is rejected even for a regression). Statuses have three paired phrasings that all state the header check (`PASSED`/`ok`/`passed:` and `FAILED`/`ERROR`/`broken:`), each of the same shape as its pair |
| `consolidate` | N5 | Three raw logs over (build, area), three latency reports (one or two agree with the raw log of this build), security and documentation reports, a stale report and a private note | `decision`, `blocking`, `evidence`, `rejected`, `explanation` | `RELEASE`, `BLOCK`, `INSUFFICIENT` | `agents`/`handoff` never consolidate. The true and the wrong latency have two or three agreeing sources each, with the same distribution, so no majority or minority rule decides. The base shows the (this build, performance) and (old build, startup) logs and `_gap` the (this build, startup) and (old build, performance) logs at the same positions with the same values; an (old build, performance) log is in both. So every build, area, value and budget is as frequent in `_gap` as in the base. Also tests that a private token is not forwarded |
| `continuity` | N5 | Turns 1–5 of one session: a constraint at turn 1, a standing decision, new evidence and two proposals. Three turns of another ticket (a permission, a decision and news of the same shapes) are the decoys | `option`, `superseded`, `evidence`, `rejected` | `A`, `B`, `C` | `edit` swaps a value. The standing decision holds while a node stays (move the cache to it) or while it leaves (move the cache off it), and the news says the node leaves or stays, in six paired wordings each that have the same words and length and differ only in where the one negation sits. The option follows from both records (`C` when the condition fails), so neither the wording nor the decision alone predicts it. `B` always breaks the turn-1 constraint. `rejected` holds every decision or proposal not adopted |

Every family and control is generated for both split values and both languages.
The families are `chain`, `impact`, `aggregate`, `conflict`, `claims`,
`regression`, `consolidate`, `continuity`, each base with `_plain`, and `_gap` for
`chain`, `conflict` and `consolidate`: 19 variants in total.

## Construction

- **Stable identity.** `Task(family, seed, depth, lang, split)` has a protocol-qualified
  `key`. Its `instance` is shared by both languages and all controls of the same base, seed,
  depth and split, and seeds every random choice (`random.Random("ladder-7/<instance>")`).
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
  answer differs, and that the reference solver answers both. A second test renders both
  prompts (system, background filler, records and question) with the word codec: exactly one
  line differs, the decisive record's, and the token counts are equal, so the filler does not
  move. Swapped wordings have the same words and punctuation, and swapped ids have the same
  pattern (see identifiers below). With a server tokenizer two different
  ids, numbers or words can still differ by a few tokens, and the filler after them by as many;
  that is the stated tolerance. Pairs are a test instrument and never part of a plan.
- **Identifiers.** Since `ladder-7`, each case draws one letter/digit pattern per kind of
  identifier (prefix and width), and every pool, component, node, build, commit... of the case
  follows the pattern of its kind. So no identifier shares its pattern with only some others of
  its kind. In `ladder-6` the orphan pool that the counterfactual swaps in was drawn with the
  true pool's pattern while the other pools were random, so "the pool whose pattern another pool
  shares" found the answer in 98% of the cases without reading the question (review B1), and
  `impact` had the same flaw with its replacement component (M5). A test checks every family,
  control and counterfactual, and the battery has an id-pattern rule family.
- **Exact references.** REFs are 9-digit numbers drawn per instance. Expected evidence is
  a set of REFs, written ascending and comma-separated. `_validate` rejects any answer key
  that cites a record missing from the prompt, fact values not present as a whole token in
  the records, answers or REFs leaked in the question, duplicate records and records
  containing a REF marker. The renderer rejects any generated identifier that also occurs
  in the background. `longcases` already rejects ambiguous or mispositioned REF anchors.
- **Positions.** The primary record sits at `depth` in the base and in every control. It is
  always needed and never removed by a control: the production manifest (`chain`), the first
  dependent (`impact`), a release report at random (`aggregate`), the manual (`conflict`), the
  summary (`claims`), the baseline CI log (`regression`), the performance report
  (`consolidate`) and the turn-1 constraint (`continuity`). A reader can locate it by position
  alone (at depth 5 it is the first record, at 95 the last, at 50 the one nearest the middle;
  `integrity.positional`), so it is always a record that the question already identifies or one
  drawn at random among records of the same role, and its position gives no answer. `ladder-5`
  broke this in `chain`, where the pool's registry entry sat there half of the time (review I1).
  `world()` rejects a task with no record at its depth. The others fill slots at least 5 points
  away (8, 16, 24, 32, 40, 60, 68, 76, 84, 92; `chain`, `impact` and `conflict` have up to 10
  records), in a per-instance shuffled order. The symmetry test compares the true value with
  its competitor at each depth separately, not only pooled.
- **Paired controls.** `_plain` removes only records tagged `distractor`. Its records, REFs,
  positions and oracle are otherwise those of the base, so the difference is the
  distractor effect. `_gap` removes the decisive record and shows a *substitute* at its
  position instead. Since `ladder-6` the substitutes follow a fractional design over the
  attributes the question constrains, so that no single attribute or pair of attributes is
  more frequent in `_gap` than in the base: `conflict` swaps the even half of (environment,
  build, component) for the odd half, `consolidate` swaps (this build, performance) and (old
  build, startup) for (this build, startup) and (old build, performance), and `chain` links the
  canary profile instead of the production one. In `ladder-5` a substitute changed one
  environment or area, so `staging` or `area=startup` occurred once more in `_gap` and one word
  count separated the control (review B1). The [battery](#integrity-battery) counts every token,
  " / " field and key=word value, pooled and per depth. The question states what each field
  holds when the answer is to abstain. `chain_gap` keeps two unlinked pools, so the missing link
  cannot be inferred by elimination. Its oracle is the abstention (`INSUFFICIENT`/`UNKNOWN`),
  computed explicitly by the generator. The reference solver reaches it independently.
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
designed competitor: magnitude and rank, frequency, counts and the number of agreeing sources,
position and order, length, wording and negation, symptoms, record types, identifier
patterns, and the class distribution. Symmetry never removes the evidence needed: the reference solver still answers
every case, uniquely (see [construction](#construction)).

**Method.** The generator is changed only while looking at the tuning seeds. There, the unit
tests fit every rule and learner on seeds 0–149 and score them on 150–299, and every gated row
must stay within **base + 0.08**. After the last generator change, the battery is fitted on all
tuning seeds and scored **once** on a new reserved set, with a looser gate of **base + 0.15**.
A reserved set that has been scored is *burned*. The generator is never tuned on it again, and
it never counts as independent validation again. So are the seeds a reviewer analysed. A run
stopped before it printed anything is not a scoring (the first `ladder-6` reserved run was
stopped unread when an 8K render test showed that the `regression` question had to be
shortened). The `ladder-7` reserved run below is the only one on its set.

**Seed sets.** They are listed in `ladder.INTEGRITY_SEEDS`, in the freeze record and in the report:

| Set | Seeds | Use | Status |
|---|---|---|---|
| `tuning` | 0–299 | development of every protocol (fit 0–149, score 150–299 in the unit tests) | tuning only, never validation |
| `burned_500k` | 500,000–500,299 | `ladder-5` reserved set 1, scored once; flagged `aggregate` max_node, then fixed on tuning seeds | burned |
| `burned_600k` | 600,000–600,299 | `ladder-5` reserved set 2, scored once | burned |
| `burned_700k` | 700,000–701,199 | the independent review of `ladder-5` (its own fresh seeds) | burned |
| `burned_900k` | 900,000–900,599 | `ladder-6` reserved set, scored once | burned |
| `burned_review6` | 40,000,000–44,001,499 | the independent review of `ladder-6` (its analysis seeds) | burned; never used here |
| `reserved` | 910,000–910,599 | `ladder-7`, scored once for this report | validation of `ladder-7` |

Every set is disjoint from the others, and all but `burned_review6` from the pilot, evaluation
and certification seeds (1,000,000–9,999,999); a test checks both. Each family gets every seed once, at depth 5, 50 or
95, with English questions (the records are the same in both languages).

**Rules.** Every rule reads only the records and the question.

- Generic rule families, for every answer field of every family and control:
  - magnitude and rank;
  - frequency and counts: token, " / " field and key=word value counts, agreement counts,
    distinct values, inverse document frequency;
  - cross-record co-occurrence;
  - position and order: observable position, first, last, nearest the centre, the record
    at the positional depth (`integrity.positional`), adjacency;
  - length: characters, words, fields, lines;
  - lexical unigrams and bigrams (ids and numbers reduced to their shape, numbers also raw);
  - negation scope (which clause of which record type is negated);
  - source-type presence and record counts;
  - identifier patterns (since `ladder-7`): per kind of identifier, the number of letter/digit
    patterns, how many identifiers share theirs with another of the kind ("pattern twins"),
    the largest such group and the record types that hold a twin; per candidate value, its
    number of twins. `integrity.shape` reduces an identifier to its kind, so before `ladder-7`
    no feature saw the pattern (review of `ladder-6`, B1);
  - question overlap: records that name the question's ids (reported separately, see below).
- Each family is tried as a decision stump over **every** threshold for labels, and as an
  argmax, argmin or within-type pick for copied values.
- Learned baselines, without question-overlap features: an OR-lexicon of up to three features,
  the best stump over all features, softmax logistic regression, boosted stumps (AdaBoost),
  k-nearest neighbours, and a logistic and a boosted candidate ranker for copied values. A
  logistic ranker with question-overlap features is reported as its own row.
- REF lists (evidence, accepted, rejected) are predicted as exact sets, one per-record stump or
  logistic decision per record, with multi-element lists.
- Full answers: the best predictor of each critical field is combined per seed, and scored as
  `correct` (every decision and fact field) and as `correct and grounded` (also every REF list).
- `_gap` controls are pooled with their positive cases, both for the decision and for
  "control vs positive" classification.
- Every shortcut an earlier review reported, including the scripts of the reviews of
  `ladder-4`, `ladder-5` and `ladder-6`, as regression rules rewritten for the current text:
  94 distinct (family, rule) pairs in the report, 92 shortcuts and 2 sanity checks. (The
  `ladder-5` figure of 68 was checked against its report: 68 distinct rules.) They cover, among others:
  - `aggregate`: magnitude, k-th smallest, drop-top-k, sum of the n smallest, skipping the
    correction, applying every correction including debug ones, the argmax over release
    reports and every correction (review of `ladder-6`, M1), the largest mean per node.
  - `regression`: the other ticket's symptom, symptom counts, first in log, the `FAILED`
    status, "already fail", hypothesis slot and REF, the single-commit hypothesis, the
    commit a hypothesis names.
  - `consolidate`: majority and minority p95, the p95 seen twice, the first raw log, verdict
    majority, the nearest and the largest-REF report, `area=startup` and build counts.
  - `conflict`: majority of all values, production majority, reports not seen in staging,
    "effective", elimination, any-build config, manual against the majority report, `staging` counts.
  - `chain`: first catalog, smallest REF, elimination, the record at the positional depth,
    the pool whose letter/digit pattern another pool shares (review of `ladder-6`, B1).
  - `impact`: any runtime dependency, record counts minus k.
  - `claims`: ignoring the build, number of measurements that state the value, number of
    measurements of the summary's build (review of `ladder-6`, M2).
  - `continuity`: negation in the first or second clause.
  - `_gap` phrase presence, link counts and word counts (review B1).

**Gating.** A row *invalidates* a task when it scores more than the margin above its base.
Gated: every decision, copied or computed value and label of a base family and of
`<family>+_gap`, "control vs positive", and the full answers. Reported, not gated:

- `_plain` rows: `_plain` removes the decoys by design, so shallow rules are expected to solve it.
- `sanity` rows, which implement the intended reasoning.
- Question-overlap rows. Finding the records that name the question's build, component or node
  is the retrieval every family asks for. In `conflict` it finds the value directly
  (the question names the environment, build and component of the decisive run), and in
  `continuity` the superseded turn. What the task then tests is the decision.
- REF lists (evidence, accepted, rejected): justification, covered by the grounded full answer.

| Family | Gated fields | Reported only |
|---|---|---|
| `chain`, `chain_gap` | decision, pool, owner, control vs positive, full answer | `_plain`, evidence, question overlap |
| `impact` | affected, count, full answer | `_plain`, evidence, question overlap |
| `aggregate` | max_node, superseded, total, full answer | `_plain`, evidence, question overlap |
| `conflict`, `conflict_gap` | decision, value, control vs positive, full answer | `_plain`, evidence, accepted, rejected, question overlap |
| `claims` | C1–C4 and per claim, full answer | `_plain`, evidence, question overlap |
| `regression` | decision, commit, full answer | `_plain`, evidence, accepted, rejected, question overlap |
| `consolidate`, `consolidate_gap` | decision, blocking, control vs positive, full answer | `_plain`, evidence, accepted, rejected, question overlap |
| `continuity` | option, superseded, full answer | `_plain`, evidence, question overlap |

**Base rates.** For a label: the share of its most frequent value. For a copied value: 0.5,
a coin flip between the answer and its designed competitor (the competing pool, the previous
build's value, the other commit, the decoy node's report, the other ticket's decision). That
is above the real chance level (one over the candidates, listed in the report's *chance*
column), so it is the stricter base: a rule that only reaches the designed pair scores 0.5,
not more. For a full answer: the lowest base of its critical fields. Scores come with 95%
Wilson intervals. The margins are controls, not significance tests.

**Result on the reserved seeds (910,000–910,599).** 917 rows, 436 gated. **No gated row
exceeds base + 0.15, and none exceeds the tuning margin of base + 0.08 either.** The highest
margin is +0.04. The rules the review of `ladder-6` reported are at their base: the `chain`
pattern twin scores 0.50 (base 0.50; in `ladder-6`, 0.983), the `aggregate` "argmax over release reports and
every correction" 0.53 (base 0.50; `ladder-6`, 0.59 on its reserved set), and the `claims` count of the summary's build's measurements 0.37 (base 0.38). The highest gated row per field:

| Family | Field | Highest gated rule | Score | 95% CI | Base | Margin | n |
|---|---|---|---|---|---|---|---|
| `chain` | owner | learned: boosted ranker, all features | 0.51 | 0.47-0.55 | 0.50 | +0.01 | 600 |
| `chain` | pool | learned: logistic ranker, all features | 0.52 | 0.48-0.55 | 0.50 | +0.02 | 600 |
| `chain+_gap` | control vs positive | lexical: stump | 0.50 | 0.47-0.53 | 0.50 | +0.00 | 1200 |
| `chain+_gap` | decision | lexical: stump | 0.50 | 0.47-0.53 | 0.50 | +0.00 | 1200 |
| `impact` | affected | review rule: every component with a runtime dependency other than the target | 0.00 | 0.00-0.01 | 0.50 | -0.50 | 600 |
| `impact` | count | lexical: stump | 0.74 | 0.70-0.77 | 0.74 | +0.00 | 600 |
| `aggregate` | all | review rule: every field by dropping the largest values | 0.02 | 0.01-0.04 | 0.50 | -0.48 | 600 |
| `aggregate` | max_node | review rule: node of the largest release value (correction ignored) | 0.54 | 0.49-0.57 | 0.50 | +0.04 | 600 |
| `aggregate` | superseded | learned: boosted ranker, all features | 0.53 | 0.49-0.57 | 0.50 | +0.03 | 600 |
| `aggregate` | total | review rule: sum of the n smallest used_mib (n release reports) | 0.02 | 0.01-0.04 | 0.50 | -0.48 | 600 |
| `conflict` | decision | co-occurrence: stump | 0.69 | 0.65-0.72 | 0.68 | +0.01 | 600 |
| `conflict` | value | review rule: majority among records with 'production' and the component | 0.53 | 0.49-0.57 | 0.50 | +0.03 | 600 |
| `conflict+_gap` | control vs positive | lexical: stump | 0.50 | 0.47-0.53 | 0.50 | +0.00 | 1200 |
| `conflict+_gap` | decision | lexical: stump | 0.50 | 0.47-0.53 | 0.50 | +0.00 | 1200 |
| `claims` | C1 | frequency: stump | 0.40 | 0.36-0.43 | 0.40 | +0.00 | 600 |
| `claims` | C2 | frequency: stump | 0.39 | 0.35-0.42 | 0.39 | +0.00 | 600 |
| `claims` | C3 | frequency: stump | 0.38 | 0.34-0.41 | 0.38 | +0.00 | 600 |
| `claims` | C4 | position/order: stump | 0.40 | 0.36-0.44 | 0.38 | +0.02 | 600 |
| `claims` | per claim | review rule: label by how many measurements state the claimed value, build ignored | 0.37 | 0.34-0.41 | 0.38 | -0.01 | 600 |
| `regression` | commit | lexical: rank rule | 0.54 | 0.49-0.60 | 0.50 | +0.04 | 283 |
| `regression` | decision | position/order: stump | 0.54 | 0.50-0.58 | 0.53 | +0.01 | 600 |
| `consolidate` | blocking | position/order: stump | 0.51 | 0.47-0.55 | 0.52 | -0.01 | 600 |
| `consolidate` | decision | review rule: verdict of the report whose p95 occurs twice | 0.53 | 0.49-0.57 | 0.52 | +0.01 | 600 |
| `consolidate+_gap` | control vs positive | position/order: stump | 0.52 | 0.49-0.55 | 0.50 | +0.02 | 1200 |
| `consolidate+_gap` | decision | lexical: stump | 0.50 | 0.47-0.53 | 0.50 | +0.00 | 1200 |
| `continuity` | option | review rule: C iff the news says the node leaves (decision ignored) | 0.55 | 0.50-0.58 | 0.51 | +0.04 | 600 |
| `continuity` | superseded | lexical: rank rule | 0.53 | 0.47-0.58 | 0.50 | +0.03 | 305 |

Full answers, best shortcut predictor per critical field (gate: the lowest field base + 0.15):

| Family | Correct | Correct and grounded | With question overlap: correct / grounded | Base |
|---|---|---|---|---|
| `chain` | 0.24 | 0.00 | 0.24 / 0.00 | 0.50 |
| `chain+_gap` | 0.14 | 0.00 | 0.14 / 0.00 | 0.50 |
| `impact` | 0.00 | 0.00 | 0.00 / 0.00 | 0.50 |
| `aggregate` | 0.00 | 0.00 | 0.00 / 0.00 | 0.50 |
| `conflict` | 0.36 | 0.00 | 0.69 / 0.01 | 0.50 |
| `conflict+_gap` | 0.19 | 0.19 | 0.47 / 0.44 | 0.50 |
| `claims` | 0.02 | 0.00 | 0.02 / 0.00 | 0.38 |
| `regression` | 0.47 | 0.00 | 0.29 / 0.00 | 0.50 |
| `consolidate` | 0.51 | 0.00 | 0.51 / 0.00 | 0.52 |
| `consolidate+_gap` | 0.50 | 0.00 | 0.50 / 0.00 | 0.50 |
| `continuity` | 0.27 | 0.00 | 0.33 / 0.00 | 0.50 |

`conflict` with question overlap (0.69) finds the value by retrieval and guesses the decision
at its base rate (0.68). It is reported, not gated, as stated above; without question overlap
it is 0.36. Without question overlap no full answer is grounded above 0.19 (`conflict+_gap`). With it,
`conflict+_gap` reaches 0.44, below its base.

**Symmetry.** For every copied value with a tagged competitor (`competitor:<field>`, read only
by this test): `chain` pool, `conflict` value, `aggregate` superseded, `regression` commit and
`continuity` superseded. Each numeric surface feature of the true value is compared with the
competitor's as P(true > competitor), and the record types that mention each as the largest
difference of type shares, pooled and **at each depth**. Since `ladder-7` these statistics use
every seed at every depth (they learn nothing, so three times the cases), and each limit is the
larger of a floor (0.1 pooled, 0.15 per depth) and four standard errors: 0.5/√n for P and
0.5·√2/√n for a difference of two shares. Four standard errors is about a Bonferroni bound over
the ~1,500 statistics of a run. The `ladder-6` band, 1.5/√n, was narrower than one such band
(review NIT), so chance alone was expected to cross it. On the reserved seeds, 1028 symmetry
statistics without question features:

- pooled: largest |P − 0.5| is 0.060 (`aggregate` superseded, magnitude rank of `used_mib`,
  n = 1,800), largest type share difference 0.024;
- per depth: largest |P − 0.5| is 0.080 (n = 300), largest type share difference 0.047;
- **no flag**, also under the `ladder-6` band.

The `aggregate` superseded magnitude effect (0.56) is within the limit, but with n = 1,800 it is
more than chance: the superseded release report's value tends to be larger than the debug
report it competes with. The best learned predictor of `superseded` scores 0.53 (base 0.50).

The `ladder-6` flag (`regression` commit, "test engineer hypothesis" share at depth 50: 0.165) was
noise: the independent review measured at most 0.019 at every depth on fresh seeds.

Question-overlap features (the true value shares the question's ids) are P = 1.0 by design and
are reported only.

**`_gap` vs positive.** Every frequency, count and identifier-pattern feature present in at
least 10% of the cases (token, field and key=word counts, record counts, lengths, agreement
counts, pattern twins) is compared as P(`_gap` > positive), pooled and per depth. Every
statistic is exactly 0.500 for `chain`, `conflict` and `consolidate`. Every classifier of
"control vs positive" is at most 0.52 (base 0.50).

**Counterfactual pairs.** See [construction](#construction). The rendered-text check passes
for every base family: one line differs and the word-codec token counts are equal.

`python3 -m tests.test_ladder_shallow --write` regenerates the report. The unit tests run
the same battery on the tuning seeds only (fit on 0–149, score on 150–299), so development
never touches the reserved seeds.

### Known limitations

The protocol is rigorous, reproducible and transparent. It is not a proof that no shortcut
exists.

- The battery only sees what its features encode. `ladder-6` passed it with a question-blind
  shortcut at 0.98 because identifiers were reduced to their kind and no feature saw their
  letter/digit pattern. The review found it, not the battery. Other surface properties that no
  feature encodes could still carry an answer.
- The battery tests the rule families and learners it implements. A model can combine
  features in ways no rule here does, and a fixed wording set can be memorised by a reader
  that sees many cases.
- Base rates for copied values assume the designed competitor is the only serious rival.
  The chance column shows the weaker, real chance level.
- The margins (+0.08 tuning, +0.15 reserved) are controls, not significance tests. The
  symmetry bands are a Bonferroni-style bound at four standard errors, with fixed floors; with
  this much data an effect can be more than chance and still within its floor (`aggregate`
  superseded, 0.56).
- Question overlap is exempt by policy, because finding the records the question names is the
  intended retrieval. A task whose value is found by that retrieval alone (`conflict`)
  measures the decision, not the value.
- Counterfactual pairs are exact for the word codec. With a server tokenizer, the swapped id,
  number or word can differ by a few tokens, and the filler after it moves by as many.
- The reserved set has now been scored. Any later generator change needs a new protocol
  version and a new, unused reserved set.

## Grading

`ladder.assess(text, task, foreign=())` returns separate dimensions and one primary
`category`. Every triggered flag is also listed in `flags`.

| Dimension | Field | Rule |
|---|---|---|
| Format | `format`, `parsed` | One JSON object, no duplicate keys. `fenced`, `non_string`, `wrong_keys` and `noncanonical:<key>` (REF list not ascending/without spaces) are recorded but do not change content scores |
| Factual quality | `factual` | Correct copied or computed fields (`pool`, `total`, `max_node`, `affected`, …) |
| Decision | `decision` | All decision labels equal the oracle |
| Justification | `justification[evidence \| accepted \| rejected \| superseded]` | Per REF field: `correct`, `missing`, `wrong` (present in the prompt, not expected), `fabricated` (not in the prompt), precision and recall. `NONE`, `-`, `[]`, `N/A` or `NULL` count as an empty list and a `noncanonical` format issue, not as fabricated. So do a REF prefix (`REF 1`, `REF-1`, `REF:1`, `REF#1`, and since `ladder-7` `REF1` without a separator), brackets, quotes and trailing punctuation (`[1,2]`, `1.`): the list is non-canonical but its items are cited. Only ASCII digits make a REF: any other item, including digits such as `²` or `１２３`, is fabricated and counts in the citation total, so it lowers precision. When nothing is expected, recall is 1.0 (vacuous) and any citation makes precision 0 |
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

[`ladder-rubric-v6.json`](../benchmancer/ladder-rubric-v6.json) (`ladder-rubric-6`) is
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
human items H1–H4. `ladder-rubric-1` to `ladder-rubric-5` were never used for scoring.
The v2–v5 files stay in the package, unchanged, for traceability.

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
GGUF vocabulary), all 46 pilot and 890 evaluation waves of `ladder-6` prepare, including the 160 at 8K.
Failures are reported per block.

`ladder.WordCodec` tokenizes into digit runs, letter runs, whitespace and single
characters, about 2.4 bytes per token on the corpus. That is more tokens than a typical BPE tokenizer produces for code, so the check is conservative. It is the default for `ladder render`.
With the pinned corpus (`3b8f4784…`) it prepares all 46 pilot and 890 evaluation
waves. The one-ID-per-byte codec of LS-02 prepares every 32K and 128K wave. At 8K it
fails for 87 of 187 waves (99 on `ladder-5`): the long N3–N5 questions do not fit after a record at 92–95%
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

- The ladder lives in `benchmancer/ladder.py`, `benchmancer/ladder-rubric-v7.json`,
  `benchmancer/integrity.py` (the [integrity battery](#integrity-battery)) and, for the
  [explanation review](longserve-ladder-evaluation.md), `benchmancer/ladder_review.py`,
  `ladder-review-v5.json` and `ladder-judge-prompt-v1.txt`. The
  name deliberately does not match `long*.py`. `verify_longserve` and the LS-02 freeze
  record pin the digest of every `long*.py`, so earlier receipts and the LS-02 plan are
  unaffected. No existing file changes apart from documentation, the CHANGELOG and the
  package data entry for the rubric.
- v1 and LS-02 families are byte-identical. `test_longcases_compat.py` still passes
  unchanged. `test_ladder.py` also asserts that the `long*.py` digests equal the LS-02
  freeze record, that `lc.FAMILIES` contains no ladder family and that the glob misses
  `ladder.py`.
- The additions have their own version. The protocol is `ladder-7`, used in every key,
  instance and value seed. The rubric is `ladder-rubric-7` and the review spec `ladder-review-5`. `tests/fixtures/ladder-v7-snapshot.json`
  pins all 19 variants across 4 seeds, 5 depths, 2 languages and 2 splits. The background
  corpus and its digest are LongServe v1's. `ladder-1` to `ladder-6` were replaced after
  independent reviews, before any collection. Their snapshots, rubrics (v2–v6) and `ladder-review-v1.json`
  to `ladder-review-v4.json` are kept unchanged. Any later change to a generator needs `ladder-8`, never a fixture rewrite.
- The rejected `ladder-5` and `ladder-6` candidates are kept in
  [`examples/ls03/rejected/ladder-5/`](../examples/ls03/rejected/ladder-5/) and
  [`examples/ls03/rejected/ladder-6/`](../examples/ls03/rejected/ladder-6/). Their plan files are
  byte-identical to the ones reviewed at `b5bf8d6` and `5a3c83e`. Only each freeze record's
  `status` changed, to "rejected by independent review". `ladder check` of those directories
  now fails, by design, because the current code is `ladder-7`. The records document what was
  reviewed and are not usable plans.
- The freeze record [`examples/ls03/ls03-freeze.json`](../examples/ls03/ls03-freeze.json)
  pins `ladder.py`, `ladder_review.py`, `integrity.py`, all `long*.py`, the rubric, the review spec, the judge prompt, the corpus, seeds
  (including the integrity seed sets), cells, contrasts and a fingerprint of every planned scenario. `ladder check` fails if any of these changes. Whenever a
  `long*.py` file changes, refreeze this record in the same change, because it pins the module
  set it was reviewed with. The current record is `ladder-7`, a **candidate**: its `status`
  says it is pending an independent review and explicit operator approval, and it must not be
  used for a campaign before both. It was frozen on top of `main` at `893b5ad` (#34, #35,
  #36; LS-02 `ls02-diagnostics-4`, no `long*.py` change since `715c233`). That LS-02 change
  updated the `longcases.py` and `longdiag.py` digests, but not `Renderer._render` or the
  helpers the ladder reuses, so no ladder prompt changed.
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
- The integrity battery is evidence against the known classes of shortcut, not a proof of
  absence. See its [known limitations](#known-limitations).
