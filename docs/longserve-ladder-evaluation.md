# LS-03 explanation evaluation and certification

[LS-03 ladder](longserve-ladder.md) · [Campaign](longserve-ladder-campaign.md) · [Review spec](../benchmancer/ladder-review-v9.json) · [Judge prompt](../benchmancer/ladder-judge-prompt-v1.txt) · [Code](../benchmancer/ladder_review.py)

This is the operator's decision for how LS-03 explanations are evaluated. It is
preregistered in `ladder-review-v9.json` (`ladder-review-9`, for protocol `ladder-11`), whose SHA-256 is pinned in
`ladder_review.SPEC_SHA256` and in the [freeze record](../examples/ls03/ls03-freeze.json),
together with the judge prompt. Nothing here has run. Running the judge is inference and
needs its own approval.

Explanations are asked for in `regression` and `consolidate` and their controls. That is
230 responses per evaluated configuration in the evaluation plan (60 `regression`,
40 `regression_plain`, 60 `consolidate`, 40 `consolidate_plain` and 30 `consolidate_gap`).

## Four layers

| Layer | What it scores | Status |
|---|---|---|
| Deterministic | format, facts, decision, justification, leak, `correct`, `grounded`, `explanation.auto` ([grading](longserve-ladder.md#grading)) | Final. Nothing below changes it |
| Judge | H1–H4 for every explanation | Provisional, recorded as such |
| Human sample | H1–H4 for a blinded stratified sample | Definitive explanation quality |
| Agreement | human–human and judge–human | Reported with every human score |

### A wrong critical decision is never compensated

The semantic, factual, decision and justification components stay separate:

- `correct` depends only on the decision and factual fields. Abstention counts as a decision, or as an `UNKNOWN` fact.
- `grounded` also requires clean justification (no missing, wrong or fabricated REF), no
  leak, no unsupported context and an explanation where one is asked for. A correct
  justification cannot turn a wrong decision into `correct`. A wrong justification turns a
  correct answer into `correct` but not `grounded`.
- `explanation.auto` is 0 unless the decision and facts are right and A1 holds.
- A judge record is attached with `ladder_review.attach`, which changes only
  `explanation.judge` and `explanation.quality`.

`tests/test_ladder_review.py` covers this. In every explained family, a wrong decision
with a perfect justification, a full explanation and a 6/6 judge score stays wrong:
`correct`, `grounded` and `strict` are false, and `auto` is 0. A missing or wrong
justification, or an empty explanation, leaves `correct` true and `grounded` false.

A leak of a private token is reported in `leak` and as the primary category `leak`, and
it makes the answer not `grounded`. It does not change `correct`, which only describes the
decision and facts. Reports therefore show `correct`, `grounded` and leaks side by side
(`ladder score` returns all three).

## Judge (provisional)

- The prompt is [`ladder-judge-prompt-v1.txt`](../benchmancer/ladder-judge-prompt-v1.txt), SHA-256
  `7ae36a31…dbe18`. The judge sees the task's records (not the background), the
  question, the reference answer, the answer and the explanation. It returns H1–H4, an
  `ambiguous` flag and a short rationale. `ladder_review.judge_prompt` renders it offline.
- Before any judge run, the operator pins `model_id`, `model_version` (a weights digest
  or an API snapshot) and `model_family`. The prompt SHA-256, `ladder-rubric-11` with its
  SHA-256, temperature 0 and `ladder-review-9` are fixed by the spec. `judge_problems`
  rejects a configuration with a missing or different value.
- The judge must not be an evaluated model, and the list of evaluated models is required.
  An empty list is rejected, and so is any entry without both `model_id` and `model_family`
  as declared by the operator: an alias such as `longserve-live` says nothing about lineage.
  - **Ids are normalised before comparing:** case is folded, and the organisation prefix,
    the file extension and quantisation or format tokens (`gguf`, `awq`, `q4_k_m`,
    `iq3_xxs`, `fp16`, …) are removed. `Qwen/Qwen3.6-35B-A3B-AWQ`,
    `qwen3.6-35b-a3b-q4_k_m.gguf` and `Qwen3.6-35B-A3B` are the same model. An id that is
    a token prefix of the other also matches.
  - **Families are compared by lineage:** the alphabetic stem (`qwen3`, `Qwen2.5` and
    `Qwen` are all `qwen`), mapped through the spec's `family_aliases` table (`QwQ`,
    `CodeQwen` → `qwen`; `CodeLlama`, `Vicuna` → `llama`; `Mixtral`, `Codestral`,
    `Devstral` → `mistral`; `CodeGemma`, `Gemma`, `Gemini` → `google`; `GPT`, `o` →
    `openai`; `Claude` → `anthropic`). The stem of each model id counts as a family too,
    so `QwQ-32B` is rejected as a judge of `Qwen3.6-35B-A3B` whatever family it declares.
  - **Distilled, merged and fine-tuned ids** (`ladder-review-4` and later, `ladder_review.lineage`):
    every family of the spec's `known_families` list named anywhere in a model id counts,
    and so does the name next to a lineage marker (after `distill`, `distilled`, `merge`,
    `merged`, `finetune`, `ft` or `from`; before `based`, `distill`, `distilled` or
    `tuned`). So `deepseek-r1-distill-qwen-32b` counts as `deepseek` and `qwen` and cannot
    judge a `qwen` model, and `hermes-3-llama-3.1-8b` counts as `llama`. Since
    `ladder-review-5`, tokens count by their alphabetic stem, so versioned names match too:
    `DeepSeek-R1-Distill-Qwen2.5-32B` counts as `deepseek` and `qwen`, `Qwen2.5-Llama3-Merge`
    as `qwen` and `llama`, `mistral-nemo-qwen2.5-slerp` as `mistral` and `qwen`. Since
    `ladder-review-6`, a known family name (or alias) of at least four letters also counts as
    a prefix of a token's stem (review of `ladder-7`, M1): `QwenLong-L1-32B` counts as `qwen`,
    and `FuseO1-DeepSeekR1-QwQ-SkyT1-32B` as `deepseek` and `qwen` (through `QwQ`), so neither
    can judge a Qwen or DeepSeek-R1 model. Since `ladder-review-7` such a name counts anywhere
    inside a token, with the token's digits removed so that a match runs across them (review of
    `ladder-8`, M1): `OpenLLaMA-7B`, `MetaLlama3-8B` and `Hermes3Llama-8B` count as `llama`,
    `NousHermes2Mixtral` as `mistral`, `Llama3Qwen-merge` as `llama` and `qwen`,
    `DeepSeekR1DistillQwen-32B` as `deepseek` and `qwen`, and `SkyT1Qwen` as `qwen`. Shorter
    names match only whole stems, so `philosopher-7b` is not `phi`. Since `ladder-review-8`
    (review of `ladder-9`, M2) same-vendor names are mapped by `family_aliases` (`chatglm`,
    `visualglm`, `codegeex` and `cogvlm` are `glm`, so `GLM-4-9B-Chat` and `ChatGLM3-6B` are
    both `glm`; `tinyphi` is `phi`, `yicoder` is `yi`), and the id's camel-case parts count as
    tokens, so a family shorter than four letters (`glm`, `mpt`, `phi`, `yi`, `gpt`) matches a
    whole part: `TinyPhi` is `phi`. Since `ladder-review-9` (review of `ladder-10`, M1) a token
    that is an alias as a whole counts only as that alias, and the alias table maps `minigpt`,
    `vicuna` and `llava` to `llama` (so `MiniGPT4` is `llama`, not `openai`: MiniGPT-4 is built on
    Vicuna), `command` and `aya` to `cohere`, `internvl` to `internlm` and `moonshot` to `kimi`;
    tests check each pair in both directions. Matching fails safe: a name that merely contains a
    family of four or more letters is taken as that family and rejects the judge (`ollama` is
    `llama`, `Marcoroni` is `qwen` through `marco`); the operator then picks another judge. Names
    that only look alike do not match, and tests keep the reviewer's cases: `OLMo` is not `o1`
    (openai), `dolphin` is not `phi`, and `ollama/qwen2.5:7b` is `qwen`, not `llama` (the org
    prefix is removed first).
  - **Limitation:** lineage is only as good as the declared families, the alias table and the
    known family list. A fine-tune, distillation or merge published under an unrelated name,
    with no known family in its id, passes unless the operator declares its base family. The
    operator must declare the base family of every evaluated model and of the judge, including
    the teacher or base model of any distilled or merged model.
  - Any match rejects the judge.
  - The judge record lists the evaluated models it was checked against (`independent_of`).
- Every judge record has `status: "provisional"` and `definitive: false`. It also keeps
  the judge configuration. An unparseable or out-of-scale reply is kept with `band: "none"`,
  never retried into a better score.
- Bands use the total H1+H2+H3+H4 (0–6): low 0–2, mid 3–4, high 5–6. An `ambiguous` reply
  is placed in the mid band. A missing or invalid reply is in the band `none`.
- The judge alone never certifies explanation quality. Judge scores are reported as
  provisional, next to the human results and the judge–human agreement.

## Blinded human review of a stratified sample

**Strata:** family × outcome (`correct` or not) × judge band (low, mid, high, none). That
gives 5 × 2 × 4 = 40 possible strata per configuration.

**Allocation** (`ladder_review.sample`):
- Every non-empty stratum gets `min(size, 3)` items.
- The rest of the 60-item target is split in proportion to each stratum's remaining size
  (largest remainder; ties by stratum key).
- The sample therefore covers every stratum. It includes correct and incorrect answers,
  ambiguous ones (the mid band) and discrepant ones.

**Discrepant:** a high judge band with `auto = 0`, or a low band with `auto ≥ 5/6`.
Discrepant items are drawn first within their stratum, up to 6 per stratum. Every
incorrect answer in the high band is discrepant, because its `auto` is 0.

**Ambiguous:** items the judge marks ambiguous have their own minimum. After the
discrepant ones, up to 2 per stratum are drawn. A stratum's floor is therefore
`max(min(size, 3), discrepant drawn + ambiguous drawn)`.

**Determinism:** within each stratum, items are sorted by `response_id` and shuffled with
`random.Random("ladder-review-9/sample/<stratum>")`. The sample does not depend on input
order. Tests check that a shuffled input gives the same sample and packets, that every
stratum gets at least `min(size, 3)` items and an overlap item, and that correct,
incorrect, ambiguous and discrepant cases are present.

**Raters:**
- There are two raters.
- In each stratum, `ceil(25%)` of the sampled items (at least one) form the overlap, rated
  by both. The rest alternate between the raters.
- Six pilot responses are used for calibration and never counted.
- Agreement is computed before any adjudication.

**Blinding** (`ladder_review.packets`):
- Raters see a blind ID (`B0001`…), the family, the language, the task records, the
  question, the reference answer, the answer, the explanation and the human items.
- Records are shown **sorted by REF number**, never in prompt order. In prompt order the
  primary record's rank gives the depth away: it is first at depth 5 and last at depth 95.
  A test checks the order and that the rank no longer depends on the depth. The judge
  prompt uses the same order.
- They never see the model, configuration, arm, profile, window, depth, run, wave,
  response ID, judge score, deterministic category, `auto` or the other rater's scores.
- The blind-ID key stays with the coordinator.
- Each rater's packet is shuffled with its own seed.
- A test checks that no hidden field or value appears in the packets.

## Agreement

- **Human–human (primary):**
  - Krippendorff's α per H item, ordinal metric, over the overlap items.
  - Quadratic-weighted Cohen's κ for two raters.
  - Fleiss' κ if three or more raters are used.
- **Judge–human:**
  - Quadratic-weighted Cohen's κ per H item between the judge and each rater, on every human-rated item.
  - A judge band × human band confusion table.
- **Thresholds:** α ≥ 0.80 is reliable and 0.667–0.80 tentative. An H item below 0.667
  is reported as unreliable and not interpreted.
- **Undefined values:** when the expected disagreement is zero, for example when every
  rating is identical, α and κ are reported as *not estimable*, never as 1.0. Cohen's κ
  drops pairs with a missing rating, and `complete_pairs` reports how many were used and
  dropped.
- High judge–human agreement never promotes the judge to a definitive score.
- **Implementation check:** `ladder_review` implements all three statistics. Tests
  reproduce published values: Krippendorff's 2011 reliability example (nominal 0.743,
  ordinal 0.815, interval 0.849) and the standard Fleiss example (0.210).

### Limitations

- A 15-item overlap gives wide intervals for α and κ. Treat them as a check for gross
  disagreement, not as a precise reliability estimate.
- κ is unstable when one score dominates, e.g. H4 = 1 almost everywhere. Report the raw
  agreement and the marginals with it.
- Raters see the reference answer. This makes scoring faster and more consistent, but it
  can also anchor them.
- The judge may share biases with the evaluated model even when its family differs.
- Records are in English. Spanish explanations (20 of 230) need a rater who reads Spanish.
- Three strata are a small sample. A stratum estimate describes the sample, not the
  population, unless it is reweighted by stratum size.

## Human effort (estimate before the campaign)

This is per evaluated configuration with two raters. The assumption is 6 minutes per item
(10 pessimistic): a rater reads 8–10 short records, the answer and an explanation of at
most 1,200 characters, then scores four items. Calibration adds six items per rater. The
figures come from `ladder_review.planning_effort()`.

| Scenario | Sampled items | Overlap | Items per rater | Hours per rater (6 min / 10 min) | Total hours |
|---|---|---|---|---|---|
| Nominal: 60-item target | 60 | 15 | 43.5 | 4.35 / 7.25 | 8.7 / 14.5 |
| Maximum the rules allow (`ladder_review.bounds`) | 165 | 55 | 116 | 11.6 / 19.33 | 23.2 / 38.7 |

**How the maximum is derived.** Per possible stratum, the largest floor is:
- 6 where an item can be discrepant: the high band, or the low band with a correct answer;
- 3 elsewhere. The ambiguous minimum of 2 fits inside the 3 of the mid band.

Per family this gives 18 items for correct answers and 15 for incorrect ones. Over 5
families that is 165 items, with 55 rated by both raters. It is below the 230
explanations available.

A test checks that `sample()` never exceeds this over 150 random corpora, and builds a
corpus that reaches it exactly. The `ladder-review-1` "upper" row (90 items, 6.6 h) was not
a bound. It ignored the `none` band and the discrepant minimum.

The actual stratum sizes are only known after collection. `ladder_review.effort` recomputes
the figures from the real sample before rating starts. Each additional configuration
adds the same effort again.

## Seeds: exploration is not certification

The evaluation plan (10 seeds per cell, 790 waves) is **exploratory**. It finds where the
model fails and estimates effects with wide intervals. It is not statistical
certification, and no LS-03 report may call it one. With 10 seeds, even 10/10 only gives
a 95% Wilson lower bound of 0.72.

### Certification subset

Status: specified, **not frozen and not executed**. It needs a separate approval, a
freeze record and its own window.

- **Cells:** the 17 campaign variants at 32K, depth 50, `en`: 510 waves, about 1.40 h (2.11 h
  pessimistic) with the LS-03 estimate. Experimental families (`claims` since `ladder-11`, under
  the campaign rule) have no certification cell and contribute nothing to certification scores.
- **Seeds:** at least 30 distinct seeds per cell, from `<protocol>/certification`
  (`ladder-11/certification` today). A test checks that they are disjoint from the pilot
  and evaluation seeds and absent from the freeze record.
- **Intervals:**
  - Wilson 95% interval per cell for `correct`, `grounded` and, in `_gap`, correct abstention.
  - Paired `_plain` − base differences, with exact McNemar tests and Newcombe intervals.
  - Holm correction across the 7 base/control contrasts of the campaign families.
- **Preregistered acceptance criteria:**
  - A family passes when the Wilson lower bound is ≥ 0.70 (at least 26/30) for **both**
    `correct` and `grounded`, in its base and its `_plain` cell. `correct` alone would
    accept all-fabricated or wrong evidence. `grounded` also needs complete, correct
    justification, no unsupported context and, where asked, an explanation.
  - A `_gap` control passes when the lower bound of correct abstention is ≥ 0.70, with
    `grounded` as above.
  - **Leaks, with run scope:** any leak in any wave of the certification run fails the
    whole run, whichever family's wave it appears in. That covers the `consolidate`
    private token and a foreign receipt from another wave. A leak is contamination of the
    run, not a property of one family.
  - A level (N2–N5) is certified only if every family of that level passes.
  - Explanation quality is reported from the human sample and is not an acceptance
    criterion.
- Only the operator may change these criteria, and only before the certification
  freeze. After collection they are fixed.

For reference, these are the Wilson 95% lower bounds with 30 seeds: 30/30 → 0.886,
29 → 0.833, 28 → 0.787, 27 → 0.744, 26 → 0.703, 24 → 0.627.
