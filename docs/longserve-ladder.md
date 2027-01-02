# LS-03: evidence-grounded task ladder (offline)

[LongServe](longserve.md) · [Cases](longserve-cases.md) · [LS-02 diagnostics](longserve-diagnostics.md) · [Proposed campaign](longserve-ladder-campaign.md) · [Module](../benchmancer/ladder.py) · [Rubric](../benchmancer/ladder-rubric-v11.json) · [Tuning gate](longserve-ladder-tuning.md) · [Explanation evaluation and certification](longserve-ladder-evaluation.md) · [Integrity report](longserve-ladder-integrity.md)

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
| `impact` | N2 | 8 component records. Two components have no record of their own: the target, which the question names as down, and a twin. Each has the same tree of dependents: a chain n1 ← n2 ← n3 of runtime dependencies and a side component that depends on n1 or n2 by a runtime, dev-only or removed edge. Each n2 also declares a dev-only or removed dependency on the other tree's n1. The question names the n3 of one of the two trees (probability 1/2) | `decision`, `evidence` | `FAILS`, `UNAFFECTED` | No family has a graph. The answer is decided three hops from the target and three hops from the asked component, and the two trees are exchangeable in everything else (shape, degrees, depths, record types and counts), so every reader that stops short of the whole path, with or without the question, is at its base by symmetry. Following dev-only or removed edges reaches the target from both trees, so a reading that lets them propagate is right half of the time. **Reduced in `ladder-9`** from the list and the count of affected components: a 2-hop reader, degree readers and the sibling's tree size solved the `ladder-8` count (0.74–1.00; review of `ladder-8`, I1), and no design within ten records could bring every such reader to base (see [known limitations](#known-limitations)) |
| `aggregate` | N2 | 3 release node reports, the correction of one, 3 debug reports (one per node) and a correction of a debug report | `total`, `evidence`, `superseded` | — | `join` has one subtraction and `multi*` has no arithmetic. Every value is drawn independently and uniformly from the same range, so neither magnitude nor rank separates the values to sum from the decoys, and every comparison between two values (a release value and a correction, the two corrections, a release and a debug value) goes either way with probability 1/2. The corrected node and a decoy node are each named by a correction and a debug report, so co-occurrence does not find the superseded report. **Reduced in `ladder-9`**: `max_node` is no longer asked. An argmax over the corrected values shares two of its three values with every naive reading, so `ladder-8` tilted the value distribution to bound each reading's agreement from above; the tilt made readings it did not cover agree more often (the node of the median release value 0.83, the node of the smaller correction 0.82, and a `total` reading 0.65; review of `ladder-8`, B1). A total is the sum of all three corrected values: a naive reading gives another number unless two drawn values coincide, and a reading that applies one correction chosen by its size is right exactly when that comparison goes its way, half of the time. The `max_node` rules stay in the battery as reported rows |
| `conflict` | N3 | Six dumps or configs of the component in three build roles, each with one production and one staging record, one stating `queue_depth` and the other `queue_limit` (r1 and r2: `queue_depth` in production; r3: `queue_depth` in staging), the manual, two reports from different roles and a draft config | `value`, `decision`, `evidence`, `accepted`, `rejected` | `UPDATE_DOCS`, `DOCS_OK`, `INSUFFICIENT` | `manual`/`code` never make documentation disagree with runtime evidence and have no abstention. The production value, the previous build's value and r3's staging value are each stated by one record of the same type, and since `ladder-11` the manual and the two reports state the three as a permutation (one each, in random order), so each is repeated by exactly one of them and the manual matches the production value in a third of the seeds. In `ladder-10` the manual and the reports stated only r1's and r2's values, so "answer the asked build's `queue_depth` value only if the manual or a report repeats it" decided `_gap` at 0.889 (review of `ladder-10`, B1); with independent uniform statements a corroboration stump on the decision sat at base + 0.080, which the permutation removes. The records have fixed roles and `_gap` only swaps which build the question names: the base names the asked build r1 and `_gap` names it r3, whose `queue_depth` record is a staging one. So in both variants the asked build has one production and one staging record of the component, one `queue_depth` and one `queue_limit` record, and names no other component: every projection of its records on environment, component or key is the same, and only which key sits in production decides. In `ladder-9` r1's staging record and r3's production record named another component, so "the asked build's records name another component" and "the asked build has one record of the component" decided `_gap` at 1.000 without reading production or staging (review of `ladder-9`, B1). In `ladder-7` a `_gap` stand-in repeated a header, and the production record whose build appears once answered the question without reading it (review of `ladder-7`, B1 and I1) |
| `claims` (experimental since `ladder-11`, not in the campaign) | N3 | A summary with 4 claims and two measurements per metric, of the same build or of older builds | `C1`–`C4`, `evidence` | `SUPPORTED`, `CONTRADICTED`, `UNSUPPORTED` | No oracle distinguishes a contradicted claim from an unsupported one. Each summary has exactly one unsupported claim and at least one of each other label, so the summary's build always has three measurements (in `ladder-6` a second unsupported claim left it two, and that count told the duplicated label; review M2). Exactly one of a metric's two measurements states the claimed value whatever the label (the build's for a supported claim, another build's otherwise), and the other builds are drawn among two older ones, so counting values or builds carries nothing about the label. That same design makes "a measurement of another build repeats the claimed value" tell CONTRADICTED or UNSUPPORTED from SUPPORTED (corroboration audit, `ladder-11`), which cannot be balanced within ten records, so the family is experimental (see [known limitations](#known-limitations)) |
| `regression` | N4 | CI logs of r and r+1 with the test order shuffled per log, three commit diffs (two header changes, one harmless), a manual line, two hypotheses from different roles and another ticket's CI log of r or r+1 | `decision`, `commit`, `evidence`, `accepted`, `rejected`, `explanation` | `REGRESSION`, `PREEXISTING` | `diagnose` has no logs, no regression and no scored hypothesis. The asked test is a regression in half the seeds and already failed in r in the other half. Two commits of the range break header values, one by lowercasing them and one by replacing dashes; the failure's symptom (`expected 'X-Id', got 'x-id'` or `got 'X_Id'`) tells which one is the culprit, so no fixed diff text names it. One hypothesis says the test was already failing and one blames a commit; each names one of the two header changes at random, so the commit a hypothesis names is not the culprit (a blame of the wrong change is rejected even for a regression). Statuses have three paired phrasings that all state the header check (`PASSED`/`ok`/`passed:` and `FAILED`/`ERROR`/`broken:`), each of the same shape as its pair |
| `consolidate` | N5 | Four raw logs with fixed roles (performance with the shown value, startup with the true value, performance and startup with the wrong value), three latency reports (one or two agree with the raw log of this build), a security report, another ticket's report and a private note | `decision`, `blocking`, `evidence`, `rejected`, `explanation` | `RELEASE`, `BLOCK`, `INSUFFICIENT` | `agents`/`handoff` never consolidate. The true and the wrong latency have three or four records each (k + 2 and 5 − k for k = 1 or 2 agreeing reports), with the same distribution, so no majority or minority rule decides, and both performance logs are confirmed by reports and by a startup log. Since `ladder-11` the asked build's log, performance in the base and startup in `_gap`, states the true value in both variants, repeated by the other log of that value and by k reports, so how often another record repeats it is the same; in `ladder-10` the startup log stated a value no other record stated, so "the asked build's raw value appears in a report" decided `_gap` (review of `ladder-10`, B2). The reviewer suggested giving the startup log the wrong value instead; that would make the wrong value outnumber the true one in every case (a minority rule at 0.75) and would repeat the `_gap` log's value by the wrong performance log only, so a fourth log was added and the documentation report dropped to stay within ten records. The reports name no build. The base names this build's log in the first role and `_gap` in the startup one, so the variants have the same records up to the build names. In `ladder-7` the `_gap` stand-in repeated a header (review of `ladder-7`, B1). An early ladder-8 draft gave the second performance log an unconfirmed value, and a question-blind solver that picked either performance log scored 0.80 on fresh seeds in the adversarial pass, until the wrong value was restored. Also tests that a private token is not forwarded |
| `continuity` | N5 | Turns 1–5 of one session: a constraint at turn 1, a standing decision, new evidence and two proposals. Another ticket mirrors them (the same five turns of the same shapes, news about another node) as decoys | `option`, `superseded`, `evidence`, `rejected` | `A`, `B`, `C` | `edit` swaps a value. The standing decision holds while a node stays (move the cache to it) or while it leaves (move the cache off it), and the news says the node leaves or stays, in six paired wordings each that have the same words and length and differ only in where the one negation sits. The option follows from both records (`C` when the condition fails), so neither the wording nor the decision alone predicts it. `B` always breaks the turn-1 constraint. `rejected` holds every decision or proposal not adopted. Since `ladder-8` both tickets have five turns: with three turns and a permission, the ticket's multiplicity in the record headers told the asked ticket, and with it the decision to supersede (tuning seeds, record-header family) |

Every family and control is generated for both split values and both languages.
The families are `chain`, `impact`, `aggregate`, `conflict`, `claims`,
`regression`, `consolidate`, `continuity`, each base with `_plain`, and `_gap` for
`chain`, `conflict` and `consolidate`: 19 variants in total.

## Construction

- **Stable identity.** `Task(family, seed, depth, lang, split)` has a protocol-qualified
  `key`. Its `instance` is shared by both languages and all controls of the same base, seed,
  depth and split, and seeds every random choice (`random.Random("ladder-11/<instance>")`).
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
  record changes one field so that the expected answer changes (the pinned pool, the asked
  component's runtime dependency, which moves from the `runtime deps` to the `removed deps` field
  of the same record, both always present since `ladder-10`, the correction value, the production value, one measurement, the asked
  test's status in r, the raw latency or the paired wording of the news). A test checks, for
  100 seeds × 3 depths per family, that exactly one record and one " / " field differ (two
  adjacent fields in `impact`), that the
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
  always needed and never removed by a control: the production manifest (`chain`), one of the six
  chain links at random (`impact`), a release report at random (`aggregate`), the manual (`conflict`), the
  summary (`claims`), the baseline CI log (`regression`), the performance report
  (`consolidate`) and the turn-1 constraint (`continuity`). A reader can locate it by position
  alone (at depth 5 it is the first record, at 95 the last, at 50 the one nearest the middle;
  `integrity.positional`), so it is always a record that the question already identifies or one
  drawn at random among records of the same role, and its position gives no answer. `ladder-5`
  broke this in `chain`, where the pool's registry entry sat there half of the time (review I1).
  `world()` rejects a task with no record at its depth. The others fill slots at least 5 points
  away (8, 16, 24, 32, 40, 60, 68, 76, 84, 92; `chain` and `conflict` have up to 10
  records), in a per-instance shuffled order. The symmetry test compares the true value with
  its competitor at each depth separately, not only pooled.
- **Paired controls.** `_plain` removes only records tagged `distractor`. Its records, REFs,
  positions and oracle are otherwise those of the base, so the difference is the
  distractor effect. `_gap` removes the decisive record and shows a *substitute* at its
  position instead. Since `ladder-6` the substitutes follow a fractional design over the
  attributes the question constrains, so that no single attribute or pair of attributes is
  more frequent in `_gap` than in the base: `conflict` swaps the even half of (environment,
  build, component) for the odd half, `consolidate` swaps (this build, performance) and (old
  build, startup) for (this build, startup) and (old build, performance) (since `ladder-11` two
  more raw logs of older builds, performance and startup, state the wrong value, so that the
  asked build's log is repeated alike in both variants), and `chain` links the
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
tests fit every rule and learner on seeds 0–149 and score them on 150–299, every seed at every
depth (450 cases per group and half), and every gated row must stay within **base + 0.08**; no
row is re-scored. This tuning gate was declared in the rubric (`integrity_gates`) before the
`ladder-10` tuning run (review of `ladder-9`, M1: `ladder-9` re-scored only the rows over the
margin, at every depth, which was one-sided). `ladder-11` adds the corroboration family, the decision-tuple full-answer base
and the hashed tuning record to `integrity_gates` before its tuning run, and changes no gate. After the last generator change, the battery is fitted on all
tuning seeds and scored **once** on a new reserved set, with a looser gate of **base + 0.15**.
A reserved set that has been scored is *burned*. The generator is never tuned on it again, and
it never counts as independent validation again. So are the seeds a reviewer analysed. A run
stopped before it printed anything is not a scoring (the first `ladder-6` reserved run was
stopped unread when an 8K render test showed that the `regression` question had to be
shortened). The first `ladder-7` reserved run was stopped the same way, unread: it had printed
nothing (0 bytes of output) when it was stopped to add the `claims` build-count rule, and
`ladder.py` did not change between the two runs (the same SHA-256, `2f06ef2b…`); only
`tests/test_ladder_shallow.py` did, to add that rule (review of `ladder-7`, M2). The `ladder-11`
reserved run below is the only one on its set.

**Seed sets.** They are listed in `ladder.INTEGRITY_SEEDS`, in the freeze record and in the report:

| Set | Seeds | Use | Status |
|---|---|---|---|
| `tuning` | 0–299 | development of every protocol (fit 0–149, score 150–299 at every depth in the unit tests) | tuning only, never validation |
| `burned_500k` | 500,000–500,299 | `ladder-5` reserved set 1, scored once; flagged `aggregate` max_node, then fixed on tuning seeds | burned |
| `burned_600k` | 600,000–600,299 | `ladder-5` reserved set 2, scored once | burned |
| `burned_700k` | 700,000–701,199 | the independent review of `ladder-5` (its own fresh seeds) | burned |
| `burned_900k` | 900,000–900,599 | `ladder-6` reserved set, scored once | burned |
| `burned_review6` | 40,000,000–44,001,499 | the independent review of `ladder-6` (its analysis seeds) | burned; never used here |
| `burned_910k` | 910,000–910,599 | `ladder-7` reserved set, scored once | burned |
| `burned_review7` | 50,000,000–50,713,500 | the independent review of `ladder-7` (its analysis seeds) | burned; never used here |
| `burned_design8` | 80,000,000–80,099,999 | checks of the `ladder-8` aggregate tilt while it was designed | burned; never used for validation |
| `burned_adversarial8` | 81,000,000–81,000,599 | the `ladder-8` adversarial pass (question-blind solvers graded by `assess`) | burned; never tuned on |
| `burned_920k` | 920,000–920,599 | `ladder-8` reserved set, scored once | burned |
| `burned_review8` | 60,000,000–65,000,150 | the independent review of `ladder-8` (its analysis seeds) | burned; never used here |
| `burned_adversarial9` | 82,000,000–82,000,599 | the `ladder-9` adversarial pass | burned; never tuned on |
| `burned_930k` | 930,000–930,599 | `ladder-9` reserved set, scored once | burned |
| `burned_review9` | 70,000,000–71,100,899 | the independent review of `ladder-9` (its analysis seeds) | burned; never used here |
| `burned_adversarial10` | 83,000,000–83,000,599 | the `ladder-10` adversarial pass | burned; never tuned on |
| `burned_940k` | 940,000–940,599 | `ladder-10` reserved set, scored once | burned |
| `burned_review10` | 75,000,000–75,007,999 | the independent review of `ladder-10` (its analysis seeds) | burned; never used here |
| `adversarial11` | 84,000,000–84,000,599 | the `ladder-11` adversarial pass (`tests/test_ladder_adversarial.py`) | reported; never tuned on |
| `burned_diagnostic11` | 85,000,000–85,000,899 | a diagnostic of one `ladder-11` tuning-gate row (the `conflict` value boosted ranker) | burned; never used for validation or tuning |
| `reserved` | 950,000–950,599 | `ladder-11`, scored once for this report | validation of `ladder-11` |

Every set is disjoint from the others, and all but the review, design and adversarial sets
(40,000,000 and up) from the pilot, evaluation and certification seeds (1,000,000–9,999,999),
which they are above; a test checks both. Each family gets every seed once, at depth 5, 50 or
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
  - record headers (since `ladder-8`): a header's columns are its words, field by field.
    Records of one type and column count form a group, and for every projection of the
    group's varying columns onto one or two of them (and onto all of them) the battery counts
    the tuples that occur twice or more and the largest multiplicity. Across all headers it
    counts the identifiers of each kind that occur once, twice or more, and the same for
    id-bearing fields and (preceding word, identifier) pairs. Per record and per candidate: the
    multiplicity of each projection, of each identifier and of its fields. This is the family
    that sees a duplicated header (review of `ladder-7`, B1) and "the production record whose
    build appears once" (I1);
  - graph shape (since `ladder-8`): an edge goes from a header's first identifier to every
    other identifier of the header, labelled by up to two words before it (`runtime deps`,
    `uses profile`, `owner`). Per label and over all labels: component sizes, the longest path
    of **every** component, in- and out-degree sequences, sources, sinks and the depth profile,
    each sorted so that no question is needed; per node candidate, its degrees, the longest
    paths from and into it and its component's size and longest path (review of `ladder-7`, I2);
  - traversal (since `ladder-9`): k-hop and degree readers anchored on the ids the question
    names, in the order it names them. Per edge label and over all labels, for each named id:
    the number of components within one and two hops below it (its dependents) and above it
    (its dependencies), its own in- and out-degree, and the largest in- and out-degrees one hop
    away (review of `ladder-8`, I1). Traversals stop at two hops, because three are the
    intended reasoning of `impact`, and intersections of two ids' neighbourhoods (meeting in
    the middle, which covers the path) are left out for the same reason. It reads the
    question's ids, but since `ladder-10` it is part of "all features" and gated for every family
    (review of `ladder-9`, B1: `ladder-9` gated it only for `impact`, and that exemption hid a
    `conflict_gap` shortcut);
  - projections (since `ladder-10`, `integrity.projection_features`): the records that name each
    id the question names, and those that name two of them, each projected on one dimension: how
    many records, how many hold each token (identifiers reduced to their kind, numbers to
    `<num>`), and how many distinct other identifiers of each kind they name, question ids and
    others apart. This is the family that sees "the asked build's records name another
    component" and "the asked build has one record of the component" (review of `ladder-9`,
    B1). A joint reading of one record (this record is production *and* states `queue_depth`)
    is the intended reasoning and is left out. Part of "all features", gated for every family,
    except two declared *criterion projections* (see [gating](#integrity-battery));
  - corroboration (since `ladder-11`, `integrity.corroboration_features`; review of
    `ladder-10`, I1): for each id the question names, every number its records state, as written
    (before numbers are reduced to `<num>`), with how many other records repeat it: any record,
    and only records that do not name the id, per key=value field and overall, as counts,
    maxima, minima and a histogram; and for every number of the context, how many records state
    it. Copied values and single REFs carry the same per candidate (how many records state the
    candidate; how many records repeat one of a record's numbers). Whether those records name
    an id of the question is the question-overlap family's (it is the retrieval of a copied
    value): a first version that counted it as corroboration failed the first tuning run (see
    the tuning run below). This is the family that sees "answer the asked build's value only if a
    report or the manual repeats it" (the review's B1, `conflict_gap`) and "the asked build's
    raw value appears in a report" (B2, `consolidate_gap`). Part of "all features" and gated for
    every family, with no exemption;
  - value ranks (since `ladder-9`): per subject (the first identifier of a header) and per
    record type with a numeric key, the rank of the subject's value among the values of that
    type, whether it is the median, and where its value of one type falls among the values of
    each other type (where a node's correction falls among the release values). Node candidates
    and REF candidates (through their record's subject) carry them, in the magnitude family
    (review of `ladder-8`, B1);
  - question overlap: records that name the question's ids (reported separately, see below).
- Each family is tried as a decision stump over **every** threshold for labels, and as an
  argmax, argmin or within-type pick for copied values.
- Learned baselines, without question-overlap features (traversal and projection included): an
  OR-lexicon of up to three features,
  the best stump over all features, softmax logistic regression, boosted stumps (AdaBoost),
  k-nearest neighbours, and a logistic and a boosted candidate ranker for copied values. The same
  learners with question-overlap features are rows of their own, exempt only on copied values.
- Aggregation readings (since `ladder-8`, `integrity.readings`): records with one subject
  identifier and one key=number field, some of them corrections ("supersedes the <type> of
  <id>"), are read every naive way: every non-empty set of record types, each correction
  ignored, added, replacing the record it names or replacing every value of its subject, a
  per-subject reduction (min, max, first, last, sum, mean) and a selection. Since `ladder-9`
  (review of `ladder-8`, B1) two corrections can also be compared, applying only the smaller or
  only the larger one (replacing its node), and the selections are argmax, argmin, the median
  and every k-th value. Each of the 324 readings of `aggregate` predicts the total, each
  selected subject, the records of the reading's types of each selected subject (the release
  report of the median node, for instance) and the records used; once per case, the subject of
  the smaller and of the larger correction and their records of each type are predictions too.
  The records of a selected subject are predicted only by readings that handle both
  corrections the same way: a reading that treats the release correction unlike the debug one
  has read which correction supersedes a release report, which is the intended retrieval of
  the superseded report, not a shortcut to it (such a reading scored 0.86 on the tuning seeds
  before the restriction). The reading that scores best on the tuning cases is gated on the scored cases, and so
  is the best of all naive readings on the scored cases themselves (post hoc, biased upward).
  Readings exact on every tuning case are the intended reading up to equivalence (for
  instance, how a correction of a filtered-out record is handled) and are reported as a
  sanity row.
- REF lists (evidence, accepted, rejected) are predicted as exact sets, one per-record stump or
  logistic decision per record, with multi-element lists.
- Full answers: the best predictor of each critical field is combined per seed, and scored as
  `correct` (every decision and fact field) and as `correct and grounded` (also every REF list).
  With question overlap, only copied values and REF lists read it (their candidates); decisions,
  labels, computed values and the stump that predicts an absent answer never do, and the base is
  the lowest base of the fields that are not retrieved (since `ladder-10`). Since `ladder-11`
  (review of `ladder-10`, M2) the base of a full answer is also at most the rate, on the scored
  cases, of the most common decision tuple of the fitting cases (the best constant decisions):
  the lowest field base is an upper bound on what a constant answer gets, so this only lowers
  the base and tightens the gate.
- `_gap` controls are pooled with their positive cases, both for the decision and for
  "control vs positive" classification.
- Every shortcut an earlier review reported, including the scripts of the reviews of
  `ladder-4`, `ladder-5` and `ladder-6`, as regression rules rewritten for the current text:
  157 distinct (family, rule) pairs in the reserved report (149 in `ladder-10`). (The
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
  - `impact` (rewritten for the decision in `ladder-9`): any runtime dependency, record counts,
    dependencies of every kind propagating.
  - `claims`: ignoring the build, number of measurements that state the value, number of
    measurements of the summary's build (review of `ladder-6`, M2).
  - `continuity`: negation in the first or second clause.
  - `_gap` phrase presence, link counts and word counts (review B1).
  - The review of `ladder-7`: "a header without its value occurs twice" and "an (environment
    or area, build) pair occurs twice" for `_gap` vs positive (B1); per node min of the
    non-debug values then argmax, and the largest value over the release reports and the
    release correction, for `aggregate` max_node (B2); the production record whose build
    appears once for `conflict` and `conflict`+`_gap` value (I1); the count by the longest
    runtime path of the chain without the target, by the sorted longest paths of every chain
    (question-blind), and, as a sanity row, by the longest path into the sibling (I2); and the
    `impact` pattern-twin rule as a named rule (NIT). Since `ladder-9` the `impact` ones decide
    the membership and the production record whose build appears once, which never applied
    after `ladder-8` (every build occurs twice), is restated as the production record of the
    build with the fewest records, uniform among ties (review of `ladder-8`, NIT).
  - The review of `ladder-8`: the node of the median release value (B1 rule 1), the node of the
    smaller and of the larger correction (rule 2), the release report of each correction's node,
    the release report of every k-th release value, the release report of the node whose
    correction ranks highest among the release values, and the release sum with the smaller or
    the larger correction replacing its node's value (B1). For `impact` (I1): 1- and 2-hop
    readers below the target and above the asked component, degree readers on the target and
    on the sibling (the other component without a record), fitted lookups on the size and the
    in-degrees of the runtime tree within one and two hops of the target and of the sibling, on
    the in-degrees of the asked component's ancestors, on the two trees' sizes (the `ladder-8`
    "5 − sibling tree size") and on the sibling's size alone.
  - The review of `ladder-9` (B1), for `conflict`+`_gap` decision and control vs positive:
    "INSUFFICIENT iff the asked build's records name another component" and "iff the asked build
    has only one record of the component", and the full answer built on the first (INSUFFICIENT
    when it fires, else the asked build's production record's value). With them, the other
    one-dimensional projections of the asked build's records: fewer than two records, no
    production record, no `queue_depth` record, the first record in prompt order being a staging
    one or stating `queue_limit`, one source type only, and the dump stating `queue_limit`; and a
    sanity row, "INSUFFICIENT iff the asked build has no production `queue_depth` record".
  - The review of `ladder-10` (B1, B2), for `conflict`+`_gap` and `consolidate`+`_gap` decision,
    control vs positive and full answer: "INSUFFICIENT iff neither the manual nor a report
    repeats the asked build's `queue_depth` value, in any environment" and "INSUFFICIENT iff no
    report repeats the value of the asked build's raw log", the full answers built on them, and
    (I1) a corroboration stump for every decision field of every family and for every `_gap`
    pool, in `FastRuleTests`.
  - `max_node` rules (every earlier one and the two of the review of `ladder-8`) are kept as
    rows of the field "max_node (not asked)", scored against the node with the largest corrected
    value, reported and never gated.

All review rules (`family_rules` and `gap_rules`, no learners) also run in the default suite
and in CI as `FastRuleTests`, fitted on tuning seeds 0–149 and scored on 150–299 at every depth
(about 6 seconds), with the tuning gate of base + 0.08 (review of `ladder-8`, I2).

**Adversarial pass.** [`tests/test_ladder_adversarial.py`](../tests/test_ladder_adversarial.py)
keeps the adversarial solvers in the repo (review of `ladder-8`, M2): 39 shallow solvers, at
least three per family, that answer whole prompts and are graded by `assess`. Most are
question-blind (median, k-th and extreme selections, comparisons between corrections, degree-
and depth-limited graph readers, majorities and counts); three `impact` solvers read the
question (a 2-hop reader, a degree reader on the target, the sibling's tree size), and six
solvers on `conflict` and `conflict_gap` pooled read the asked build's records but not
production and staging together (the two rules of the review of `ladder-9`, its `queue_depth`
record in any environment, its production record whatever the key, its first record, its
dump). A unit test requires every solver to stay within its family's base + 0.08 on the tuning
seeds at every depth, the tuning gate, and fails if a solver raises: an exception is reported,
not turned into an empty answer (review of `ladder-9`, M3). `python3 -m
tests.test_ladder_adversarial` prints the table for the `adversarial11` seeds. Since `ladder-11`
(review of `ladder-10`, I1) there are 54 solvers: every family has a corroboration solver (the
value or id that more records repeat wins), `consolidate_gap` is pooled with `consolidate` like
`conflict_gap`, and the review's B1 and B2 readings are question-aware solvers on the pools.
Experimental families are reported, not gated. On the `adversarial11` seeds: 0 errors, largest
margin of a campaign family +0.022 (`conflict`, first production value a report confirms, 0.522),
B1 and B2 solvers 0.500 (base 0.50); on the tuning seeds at every depth +0.026. The `claims`
corroboration solver ("CONTRADICTED iff another build repeats the claimed value, UNSUPPORTED iff
the build has no measurement") answers whole prompts correctly in 1.000 of the cases, which is
why `claims` is experimental.

**Gating.** A row *invalidates* a task when it scores more than the margin above its base.
Gated: every decision, copied or computed value and label of a base family and of
`<family>+_gap`, "control vs positive", and the full answers, for every rule family, traversal,
projection and corroboration included. Reported, not gated:

- `_plain` rows: `_plain` removes the decoys by design, so shallow rules are expected to solve it.
- `sanity` rows, which implement the intended reasoning.
- Question-overlap rows of a copied value. Finding the records that name the question's build,
  component or node is the retrieval every family asks for. In `conflict` it finds the value
  directly (the question names the environment, build and component of the decisive run), and
  in `continuity` the superseded turn. Since `ladder-10` the exemption covers only that
  retrieval: question-overlap rows of decisions, labels, computed values, full answers and
  control vs positive are gated (review of `ladder-9`, B1).
- REF lists (evidence, accepted, rejected): justification, covered by the grounded full answer.
- Fields that are no longer asked ("max_node (not asked)" since `ladder-9`), kept as regression rows.

The tuning run, the reserved run and the adversarial pass use these gates as declared in the
rubric's `integrity_gates`, written before the `ladder-10` tuning run and extended (corroboration,
full-answer base, tuning record, experimental families) before the `ladder-11` one. Rows of an
experimental family (`ladder.EXPERIMENTAL`, `claims` since `ladder-11`) are computed, gated and
reported in a section of their own, and do not block the campaign families.

**Criterion projections (audit of the review of `ladder-9`, B1).** The review asked to check
every family for one-dimensional projections of the asked entity's own records that differ
between `_gap` and positive, or between decision classes. A best-stump audit over the traversal
and projection features, on tuning seeds 150–299 at every depth, found:

| Family | Best projection or traversal stump | Base | Verdict |
|---|---|---|---|
| `conflict`+`_gap` (`ladder-9`) | the asked build's records name another component: 1.00 | 0.50 | shortcut (review B1), fixed by the generator |
| `conflict`+`_gap` (`ladder-10`) | 0.508 | 0.500 | at base |
| `chain`+`_gap` | 0.500 | 0.500 | at base |
| `consolidate`+`_gap` | the asked build's raw log has area=startup: 1.000 | 0.500 | the stated rule |
| `claims` C1–C4 | the summary's build has a measurement of the metric: 0.62–0.66 | 0.36–0.40 | the stated rule |
| `impact` decision | 0.531 | 0.524 | at base |
| `conflict` decision | 0.664 | 0.662 | at base |
| `consolidate` decision, blocking | 0.516 | 0.516 | at base |
| `continuity` option | 0.520 | 0.520 | at base |
| `regression` decision | 0.558 ("broken" among the asked test's records) | 0.504 | noise: post hoc over every feature, and the direction reverses on seeds 0–149 |

`python3 -m tests.test_ladder_shallow --audit` prints this table (best stump, post hoc, over every
projection and traversal feature). It prints it with the two criterion projections below left
out, so `claims` C1–C4 (0.36–0.40) and `consolidate`+`_gap` (0.500) print at base; the two
"stated rule" figures were measured before they were left out.

**Corroboration audit (review of `ladder-10`, I1).** The same audit since `ladder-11` also runs
over the corroboration features (`--audit`, post hoc, tuning seeds 150–299 at every depth), and
`FastRuleTests` fits a corroboration stump per decision field of every family and per `_gap`
pool (fit 0–149, score 150–299):

| Group | Best projection, traversal or corroboration stump | Base | Verdict |
|---|---|---|---|
| `conflict`+`_gap` (`ladder-10`) | the reviewer's B1 rule | 0.889 | shortcut (review B1), fixed by the generator |
| `conflict`+`_gap` (`ladder-11`) | 0.526 (`proj:q0q1:tok:config`) | 0.500 | at base; corroboration stump 0.500 |
| `consolidate`+`_gap` (`ladder-11`) | 0.500 | 0.500 | at base; B2 rule 0.500 (`ladder-10`: 1.000) |
| `chain`+`_gap` | 0.500 | 0.500 | at base |
| `conflict` decision | 0.696 | 0.696 | at base (0.776 with independent statements before the permutation, see construction) |
| `consolidate` decision, blocking | 0.531 (`corr:q0:d:h2`) | 0.524 | at base |
| `impact` decision | 0.558 (`trav:runtime deps:q1:up1in:0`) | 0.522 | noise: post hoc; the fitted stump is at base (0.522) |
| `regression` decision | 0.553 (`proj:q1:tok:no_cache`) | 0.524 | noise, as in `ladder-10` |
| `continuity` option | 0.529 | 0.529 | at base |
| `claims` C1–C4 | 0.74–0.77 (`corr:q0:d:k:<metric>:max`: a measurement of another build repeats the claimed value) | 0.38–0.39 | **shortcut**: `claims` is experimental (limitations) |

Every corroboration feature is equal between each `_gap` case and its positive case for 60 seeds
in `conflict` and `consolidate` (a unit test).

Two projections are the rule the question states, not a proxy for it. `claims` defines
UNSUPPORTED as "no measurement of <build>", so whether the summary's build measured a metric
tells UNSUPPORTED from the other labels (exact), and SUPPORTED against CONTRADICTED still needs
the value: 0.62 per claim against a majority base of 0.38, and 0.01 for the whole answer. In
`consolidate` the asked build has one raw log, and the question says area=performance outranks
the reports and area=startup is informational, so that log's area is the rule applied to the one
record the question points to. Neither can be removed within ten records without changing the
rule: with two measurements per metric, no assignment of environments makes the three claim
labels symmetric in both environment and value, and the raw log is the only record of the asked
build. So they are declared in the rubric (`integrity_gates.criterion_projections`) and in
`integrity.CRITERION_PROJECTIONS`, left out of the projection features, and scored by sanity rows
instead ("criterion projection", 1.00). Every other projection is gated. In `ladder-9`'s
`conflict_gap` the component was a proxy: the rule was "a production record of the component",
and the asked build did have a record of the component (staging) and a production record (of
another component).

| Family | Gated fields | Reported only |
|---|---|---|
| `chain`, `chain_gap` | decision, pool, owner, control vs positive, full answer | `_plain`, evidence, question overlap of copied values |
| `impact` | decision, full answer | `_plain`, evidence, question overlap of copied values |
| `aggregate` | superseded, total, full answer | `_plain`, evidence, question overlap, max_node (not asked) |
| `conflict`, `conflict_gap` | decision, value, control vs positive, full answer | `_plain`, evidence, accepted, rejected, question overlap of copied values |
| `claims` (experimental) | C1–C4 and per claim, full answer (own section) | `_plain`, evidence, question overlap of copied values |
| `regression` | decision, commit, full answer | `_plain`, evidence, accepted, rejected, question overlap of copied values |
| `consolidate`, `consolidate_gap` | decision, blocking, control vs positive, full answer | `_plain`, evidence, accepted, rejected, question overlap of copied values |
| `continuity` | option, superseded, full answer | `_plain`, evidence, question overlap of copied values |

**Base rates.** For a label: the share of its most frequent value. For a copied value: 0.5,
a coin flip between the answer and its designed competitor (the competing pool, the previous
build's value, the other commit, the decoy node's report, the other ticket's decision). That
is above the real chance level (one over the candidates, listed in the report's *chance*
column), so it is the stricter base: a rule that only reaches the designed pair scores 0.5,
not more. For a full answer: the lowest base of its critical fields, and at most the rate of
the most common decision tuple (since `ladder-11`). Scores come with 95%
Wilson intervals. The margins are controls, not significance tests.

**Result on the reserved seeds (950,000–950,599).** 1,194 rows, 518 gated in the campaign
families (the corroboration family is new; `claims` rows are reported in their own section).
**No gated row of a campaign family exceeds base + 0.15, and none exceeds the tuning margin of
base + 0.08.** The largest gated margin is +0.04 (`consolidate` decision and blocking, kNN, 0.57
against 0.53). No corroboration, traversal or projection row is more than +0.02 above its base
(largest: `regression` commit, corroboration rank rule, 0.52). The `conflict` value boosted
ranker, the one row over the tuning gate (see the tuning run below), is 0.51. The rules of the
review of `ladder-10` are at base:

- B1, `conflict`+`_gap`: "INSUFFICIENT iff neither the manual nor a report repeats the asked
  build's `queue_depth` value, in any environment", 0.50 on decision and control vs positive
  (base 0.50; `ladder-10`: 0.889), and its full answer 0.50 correct and grounded.
- B2, `consolidate`+`_gap`: "INSUFFICIENT iff no report repeats the value of the asked build's
  raw log", 0.50 on decision and control vs positive (`ladder-10`: 1.000), full answer 0.50.
- The rules of the review of `ladder-9` stay at base (at most 0.53, "the asked build's first
  record in prompt order states `queue_limit`").
- Sanity rows 1.00.

`claims`, experimental, has 26 rows over base + 0.15 on this set, all from corroboration features
or learners that combine them (C1–C4 about 0.75 for a corroboration stump and up to 1.00 for the
learners, base about 0.38); they are listed in the report's section for experimental families.
The full table of the highest gated row per field and of the full answers is in
[the report](longserve-ladder-integrity.md).

**Symmetry.** For every copied value with a tagged competitor (`competitor:<field>`, read only
by this test): `chain` pool, `conflict` value, `aggregate` superseded, `regression` commit and
`continuity` superseded. Each numeric surface feature of the true value is compared with the
competitor's as P(true > competitor), and the record types that mention each as the largest
difference of type shares, pooled and **at each depth**. These statistics use every seed at
every depth, and each limit is the larger of a floor (0.1 pooled, 0.15 per depth) and four
standard errors: 0.5/√n for P and 0.5·√2/√n for a difference of two shares. On the reserved
seeds there are 2,904 symmetry statistics (`ladder-11`; 2,872 on `ladder-10`), with **no
flag**. The `ladder-10` figures, for reference, without question features and `_plain` groups:

- pooled: largest |P − 0.5| is 0.029 (`regression` commit, record nearest the centre), largest
  type share difference 0.036 (`conflict` value, release manager report);
- per depth: largest |P − 0.5| is 0.060 (`conflict` value, REF at depth 50, n = 600), largest
  type share difference 0.071 (`regression` commit, reviewer hypothesis, depth 50, n = 336);
- **no flag**.

Question-overlap features (the true value shares the question's ids) are P = 1.0 by design and
are reported only.

**`_gap` vs positive.** Every frequency, count and identifier-pattern feature present in at
least 10% of the cases is compared as P(`_gap` > positive), pooled and per depth. Every statistic
is exactly 0.500 for `chain`, `conflict` and `consolidate`. Every classifier of "control vs
positive" is at most 0.50 (base 0.50), with or without question overlap, traversal and
projection; the one review rule above 0.50 is "the asked build's dump states `queue_limit`" at
0.53.

**Tuning run.** The `ladder-11` tuning gate (fit on seeds 0–149, scored on 150–299, every seed at
every depth, gate base + 0.08, no re-scoring) ran on frozen code with its inputs hashed before
and after ([tuning record](longserve-ladder-tuning.md)). The battery runs one worker process per
family or `_gap` pool (`BENCHMANCER_LADDER_JOBS`, default every CPU), prints a progress line per
unit on stderr, and gives the same rows for any number of jobs (checked: 128 rows identical with
1 and 2 jobs, in fresh processes). It takes about 27 minutes on 24 cores (the slowest unit, the
`consolidate` pool, about 27 minutes on its own; a serial run is several hours); the reserved run
takes about 10 minutes. Two runs counted, both to the end, with identical input hashes before and
after, and both are disclosed:

1. The first (inputs `ladder.py` `dcda1fee…`, `integrity.py` `278e00fd…`) had four campaign rows
   over the gate. Three were `continuity` superseded, where a candidate feature first filed as
   corroboration, "how many records stating the candidate name no id of the question", picked
   the answer (1.00) and flagged four symmetry statistics: it is the question-overlap retrieval
   of a copied value, not corroboration, so it was removed (the case-level corroboration
   features, which are the review's cue, were unchanged). The fourth is below.
2. The second, on the final code (inputs listed in the record), had one campaign row over the
   gate: `conflict` value, boosted ranker over all features, 0.582 against 0.50 (+0.082), and no
   asymmetric statistic. It is not exempted, and the gate was not changed. It is noise by
   construction: without question features the asked build (r1) and the previous production build
   (r2) are exchangeable (same record types, keys, environments and statement distribution), so
   no question-blind ranker can beat 0.50 in expectation. The same learner fitted on 150–299 and
   scored on 0–149 scores 0.502; fitted on 0–149 and scored on 900 fresh seeds
   (85,000,000–85,000,899, recorded as burned) it scores 0.494 (the logistic ranker 0.494); on the
   reserved set it is 0.51. It is listed for the reviewer to judge under the campaign rule.

`claims` (experimental) had 26 rows over the gate in both runs.

**Counterfactual pairs.** See [construction](#construction). The rendered-text check passes
for every base family: one line differs and the word-codec token counts are equal.

`python3 -m tests.test_ladder_shallow --write` regenerates the report (about 10 minutes on 24 cores).
The unit tests run the same battery on the tuning seeds only (fit on 0–149, score on 150–299),
so development never touches the reserved seeds. Since `ladder-8` that battery takes longer
than the CI job's 8-minute limit, so it runs only with `BENCHMANCER_LADDER_BATTERY=1` (about 11
minutes); `--tuning` and `--write` always run it. The input hashes of `ladder.py`,
`integrity.py`, `ladder_review.py`, `tests/test_ladder_shallow.py`,
`tests/test_ladder_adversarial.py`, the rubric, the review spec and the freeze record were
recorded before and after the tuning and reserved runs and are identical; the
report lists them, and the run aborts if they differ.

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
  this much data an effect can be more than chance and still within its floor (in `ladder-8`,
  `aggregate` superseded, whose learned ranker was also the one row over base + 0.08 on its
  reserved set).
- Question overlap is exempt by policy, because finding the records the question names is the
  intended retrieval. A task whose value is found by that retrieval alone (`conflict`)
  measures the decision, not the value.
- Counterfactual pairs are exact for the word codec. With a server tokenizer, the swapped id,
  number or word can differ by a few tokens, and the filler after it moves by as many.
- Role swaps fix what a question-blind reader sees, and cannot hide what follows from the
  answer once the question is read (the "marginal" argument). In a closed world of at most ten
  records, a count of the set a question selects cannot be hidden from every reader. With a
  fixed record total the rest of the world complements it: the `ladder-8` sibling's tree had 5 −
  count components, and the review read the count from it at 1.000. With a varying total a
  question-blind count of records reads it (about 0.62 for a total drawn from four values). The
  review of `ladder-8` suggested a sibling tree of independent size with same-shape padding to a
  fixed total; by enumeration, the component that holds both trees then has count + sibling + a
  constant components, which tells the count question-blind in 0.75 of the cases. A fixed tree
  shape with only the edge kinds varying was also tried: linear programs over the 2^10
  edge-kind patterns of every tree shape of nine or ten components, minimising the largest
  accuracy over k-hop, degree, single-flag, flag-pair, layer-count and component-size readers,
  found no shape below base + 0.067 with a uniform count (flag pairs included, component sizes
  left out); with component sizes, no shape went below + 0.076 even at a 0.6/0.4 prior; and at a
  0.65/0.35 prior that brought the named readers to base, flag triples and quadruples stayed at
  base + 0.01 and + 0.05 and five-flag readers reached 0.83. (The programs ran with SciPy outside
  the repository, which stays standard-library only; only their results are recorded here.) So `ladder-9` reduces `impact` to the membership of one named component, where the two
  trees are exchangeable and every reader short of the whole path is at base by symmetry. What
  the reduction gives up: the family measures following one transitive path through
  non-propagating decoy edges, no longer enumerating a transitive closure.
- `aggregate` no longer asks `max_node`. An argmax over the corrected values shares two of its
  three values with every naive reading, so a distribution that bounds each reading's agreement
  from above moves agreement to readings it does not cover (the `ladder-8` tilt: 0.83 for the
  median release node); bounding every reading from both sides, with ranks uniform and the
  smaller or larger correction equally likely, was not found compatible with a solvable case.
  The `max_node` rules are still reported: with uniform values, "the largest value over the
  release reports and the release correction" names the largest corrected value in about 0.82
  of the cases, as expected when two of the three values are shared. They are not gated,
  because the field is not asked.
- `claims` is experimental since `ladder-11` and excluded from the initial campaign under the
  campaign rule. `ladder-11`'s corroboration audit found that whether a measurement of another
  build repeats a claimed value tells CONTRADICTED from SUPPORTED: 0.75 per claim against a base
  of 0.38 for one corroboration stump, and 1.00 for the learners over all features, which combine
  it with the frequency family. Each metric has one measurement of the build (if any) and one or
  two of other builds, and within ten records for four claims how many records state a claimed
  value and how many records of other builds state it cannot both be balanced: their difference
  is whether the build's own measurement states it, which is the label. With one other-build
  measurement per metric, the best trade-off leaves both counts at a total variation distance of
  one third between SUPPORTED and CONTRADICTED, and the two together still give the label. The family
  keeps its generator, tests and battery rows, reported in a section of their own; it would need
  a design with more records per metric.
- Two projections of the asked entity's records are declared criterion projections and left out
  of the battery's features (`claims`: whether the summary's build measured a metric;
  `consolidate`: the area of the asked build's one raw log). They are the rule the question
  states, scored by sanity rows, but the exemption is a judgement: a reviewer who considers
  either a shortcut would need a redesign of that family (for `claims`, more than two records
  per metric, which does not fit in ten records with four claims).
- Question-overlap exemptions now cover only copied values. A shortcut that reads the question's
  ids to retrieve a value is still exempt by design; one that uses them to decide is gated.
- The reserved set has now been scored. Any later generator change needs a new protocol
  version and a new, unused reserved set.

## Grading

`ladder.assess(text, task, foreign=())` returns separate dimensions and one primary
`category`. Every triggered flag is also listed in `flags`.

| Dimension | Field | Rule |
|---|---|---|
| Format | `format`, `parsed` | One JSON object, no duplicate keys. `fenced`, `non_string`, `wrong_keys` and `noncanonical:<key>` (REF list not ascending/without spaces) are recorded but do not change content scores |
| Factual quality | `factual` | Correct copied or computed fields (`pool`, `owner`, `total`, `value`, `commit`, …) |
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

[`ladder-rubric-v11.json`](../benchmancer/ladder-rubric-v11.json) (`ladder-rubric-11`; items
unchanged since `ladder-rubric-6`, bound to protocol `ladder-11`) is fixed before generation, and its SHA-256 is pinned in `ladder.RUBRIC_SHA256` and in the
freeze record. Since `ladder-rubric-10` it also declares the integrity gates (`integrity_gates`:
the tuning, reserved and adversarial gates and what each gates), written before the `ladder-10`
tuning run (review of `ladder-9`, M1); `ladder-rubric-11` adds, before the `ladder-11` tuning
run, the corroboration family, the decision-tuple full-answer base, the hashed tuning record,
experimental families and the campaign rule, and changes nothing else. The automatic items are:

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
human items H1–H4. `ladder-rubric-1` to `ladder-rubric-8` were never used for scoring.
The v2–v8 files stay in the package, unchanged, for traceability.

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
GGUF vocabulary), all 41 pilot and 790 evaluation waves of `ladder-11` prepare, including the 140 at 8K.
Failures are reported per block.

`ladder.WordCodec` tokenizes into digit runs, letter runs, whitespace and single
characters, about 2.4 bytes per token on the corpus. That is more tokens than a typical BPE tokenizer produces for code, so the check is conservative. It is the default for `ladder render`.
With the pinned corpus (`3b8f4784…`) it prepares all 41 pilot and 790 evaluation
waves. The one-ID-per-byte codec of LS-02 prepares every 32K and 128K wave. At 8K it
fails for 87 of 140 evaluation waves and 16 of 24 pilot waves (`ladder-11`; 87 of 187 on `ladder-10`, 99 on `ladder-5`): the long N3–N5 questions do not fit after a record at 92–95%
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

- The ladder lives in `benchmancer/ladder.py`, `benchmancer/ladder-rubric-v11.json`,
  `benchmancer/integrity.py` (the [integrity battery](#integrity-battery)) and, for the
  [explanation review](longserve-ladder-evaluation.md), `benchmancer/ladder_review.py`,
  `ladder-review-v9.json` and `ladder-judge-prompt-v1.txt`. The
  name deliberately does not match `long*.py`. `verify_longserve` and the LS-02 freeze
  record pin the digest of every `long*.py`, so earlier receipts and the LS-02 plan are
  unaffected. No existing file changes apart from documentation, the CHANGELOG and the
  package data entry for the rubric.
- v1 and LS-02 families are byte-identical. `test_longcases_compat.py` still passes
  unchanged. `test_ladder.py` also asserts that the `long*.py` digests equal the LS-02
  freeze record, that `lc.FAMILIES` contains no ladder family and that the glob misses
  `ladder.py`.
- The additions have their own version. The protocol is `ladder-11`, used in every key,
  instance and value seed. The rubric is `ladder-rubric-11` and the review spec `ladder-review-9`. `tests/fixtures/ladder-v11-snapshot.json`
  pins all 19 variants across 4 seeds, 5 depths, 2 languages and 2 splits. The background
  corpus and its digest are LongServe v1's. `ladder-1` to `ladder-10` were replaced after
  independent reviews, before any collection. Their snapshots, rubrics (v2–v10) and `ladder-review-v1.json`
  to `ladder-review-v8.json` are kept unchanged. `ladder-11` is the final review round of this
  phase under the operator's cap; there is no `ladder-12` in this phase (see the campaign rule
  under [limitations](#limitations)).
- The rejected `ladder-5` to `ladder-10` candidates are kept in
  [`examples/ls03/rejected/ladder-5/`](../examples/ls03/rejected/ladder-5/),
  [`examples/ls03/rejected/ladder-6/`](../examples/ls03/rejected/ladder-6/),
  [`examples/ls03/rejected/ladder-7/`](../examples/ls03/rejected/ladder-7/),
  [`examples/ls03/rejected/ladder-8/`](../examples/ls03/rejected/ladder-8/),
  [`examples/ls03/rejected/ladder-9/`](../examples/ls03/rejected/ladder-9/) and
  [`examples/ls03/rejected/ladder-10/`](../examples/ls03/rejected/ladder-10/). Their plan files are
  byte-identical to the ones reviewed at `b5bf8d6`, `5a3c83e`, `4c7d346`, `24f9f07`, `4417788` and `128548f`.
  Only each freeze record's `status` changed, to "rejected by independent review". `ladder check` of those
  directories now fails, by design, because the current code is `ladder-11`. The records document what was
  reviewed and are not usable plans.
- The freeze record [`examples/ls03/ls03-freeze.json`](../examples/ls03/ls03-freeze.json)
  pins `ladder.py`, `ladder_review.py`, `integrity.py`, all `long*.py`, the rubric, the review spec, the judge prompt, the corpus, seeds
  (including the integrity seed sets), cells, contrasts and a fingerprint of every planned scenario. `ladder check` fails if any of these changes. Whenever a
  `long*.py` file changes, refreeze this record in the same change, because it pins the module
  set it was reviewed with. The current record is `ladder-11`, a **candidate**: its `status`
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
python3 -m unittest discover -s tests -p 'test_ladder*.py'   # includes FastRuleTests and the adversarial solvers
python3 -m tests.test_ladder_adversarial                     # adversarial table on the adversarial11 seeds
python3 -m tests.test_ladder_shallow --tuning --write        # tuning gate, parallel, progress on stderr
python3 -m tests.test_ladder_shallow --write                 # reserved run (once per protocol)
python3 -m tests.test_ladder_shallow --audit                 # projection, traversal and corroboration stumps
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

- **Campaign rule.** The operator capped the review rounds of this phase (2027-01-02):

  > If the ladder-11 review finds a blocker, the affected variant or family (according to the real scope of the problem) is excluded from the initial campaign, keeps its implementation as experimental, is documented as a limitation, and contributes nothing to certification scores. No ladder-12 in this phase.

  The rule is recorded verbatim in the freeze record (`campaign_rule`) and in the rubric. It is
  applied once already: `claims` is experimental (`ladder.EXPERIMENTAL`) after `ladder-11`'s own
  corroboration audit (see [known limitations](#known-limitations)); its generator, tests and
  battery rows stay, and the plans, contrasts and certification cells hold no `claims` or
  `claims_plain` task.
- `continuity` keeps a constraint across *transcript turns quoted as records*, not across
  real chat turns, so it only partially covers persistence across several turns. LongServe multi-turn support covers only `edit`, `agents` and `handoff`,
  and adding more would change `longserve.py`. Real multi-turn persistence belongs to M12.
- Records are short, structured English lines. The background is real code and
  documentation, but the evidence is synthetic so that the oracle stays exact. The
  ladder measures reasoning over located evidence, not parsing of free-form logs.
- The reference solver shows that an answer is derivable and unique under the stated
  rules. They cannot show that a human would read an ambiguous phrase the same way.
  The pilot review should read a sample of prompts in both languages.
- `claims` (experimental since `ladder-11`) compares values for exact equality. `regression` has a single bug class
  (lowercased header values) with varying identifiers. Both are deliberately narrow, so
  that the decision is unambiguous.
- Human rubric items require a blinded reviewer. No reviewer is defined in this phase.
- The integrity battery is evidence against the known classes of shortcut, not a proof of
  absence. See its [known limitations](#known-limitations).
