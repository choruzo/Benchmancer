# Multidimensional scoring protocol

[Methodology](methodology.md) · [Derived audit of the first 200 attempts](../results/2026-12-21/audit.md) · [Original verdicts](../results/2026-12-21/final.md)

The strict verdict answers one question: did the agent deliver a correct result within budget? It stays the primary score and is never recomputed. Scoring version 1 adds separate dimensions beside it, so a correct answer in the wrong representation, a valid patch delivered late and a genuinely wrong answer are no longer the same number.

## Dimensions (scoring v1)

[scoring.py](../benchmancer/scoring.py) defines the record. Each attempt holds `version`, the dimensions below and a sorted list of `reasons`.

| Dimension | Values | Meaning |
|---|---|---|
| `strict` | pass, fail, unknown, not_applicable | The original `passed`. Infrastructure errors are unknown, and open answers awaiting review are not applicable. |
| `semantic` | pass, fail, unknown, not_applicable | Functional correctness. For coding tasks it is the independent patch grade. For structured answers it comes from field grading. |
| `format` | pass, fail, unknown, not_applicable | The strict parser accepted the answer and the keys and JSON types match the requested schema. |
| `workflow` | pass, fail, unknown, not_applicable | Required plan steps, evidence and specialist reports, checked without looking at the answer. |
| `tools` | pass, fail, unknown, not_applicable | Every tool call named an existing tool with valid arguments and usable specialist output. |
| `patch` | pass, fail, unknown, not_applicable | `patch_status`, unchanged and independent of delivery. |
| `policy` | pass, fail, unknown | No forbidden action was attempted. |
| `budget` | within, exceeded, unknown | Time, request, action and output limits. |
| `completion` | delivered, incomplete, unknown | A final answer or final message was delivered. |

The reasons distinguish invalid JSON syntax (`invalid_json_syntax`), a wrapped answer (`format_wrapped`), schema mismatch, wrong values (`semantic_mismatch`), conflicting answers (`ambiguous_answer`), invalid tool name, invalid tool arguments, invalid specialist output, missing evidence, invalid plan, policy violation, timeout, request, action and output budgets, incomplete delivery, missing or failing patches and infrastructure errors. An attempt can carry several reasons.

## Denominators

`scoring.tally` reports pass, fail, unknown and not applicable counts for each dimension. Rates use decided attempts, pass divided by pass plus fail. Coverage is decided over applicable attempts. Unknown is never counted as a pass and no attempt is dropped. Reports print unknowns as `s/d` next to the fraction, for example `40/49 (+1 s/d)`.

## Format normalization (normalization v1)

[normalize.py](../benchmancer/normalize.py) runs after the strict parser and does not change it. It accepts, in order:

1. `strict`: the historical parser, an optional single fenced block around the whole answer.
2. `fenced`: fenced JSON blocks inside prose. Every block must parse. Objects outside the fences are also candidates, and distinct objects make the answer ambiguous.
3. `embedded`: objects in prose, decoded only from top-level openings. A failed opening stops the scan, so a truncated object never yields one of its nested objects.

Input above 64 KiB, nesting deeper than 32 levels, duplicate keys, `NaN` or `Infinity`, more than eight candidates, non-object answers and malformed or truncated JSON each produce an explicit outcome. Parsing uses the standard JSON decoder only. The reference answer is consulted only after extraction finishes. Nothing is repaired, inferred or chosen by closeness to the reference.

Field grading compares each expected field with strict types (`1`, `1.0` and `true` differ). Missing keys and extra keys are schema findings. Lists may differ only in order where the task semantics allow it: the delegation lists and the failing tests in assistance. The prompts still ask for sorted lists, so a different order passes semantics and fails format.

## Semantic review (review v1)

Answers without a deterministic grader use [review.py](../benchmancer/review.py). Each rubric has an identifier and version. Criteria score 0, 1 or 2, and a fixed rule turns scores and critical failures into pass or fail.

- Human review is authoritative and must cite evidence. Humans can confirm or reject a judge verdict by its `review_id`.
- An LLM judge is opt-in (`python3 -m benchmancer.review judge … --judge-url … --judge-version …`). The record pins the judge model, version, settings and prompt digest. The judge receives only the task, the rubric and the answer between random delimiters, with an instruction to treat it as data. It never receives the candidate model, label, timing or quantization. The candidate never sees the rubric. Invalid judge output becomes an abstention.
- Abstentions and disagreements resolve to unknown. A judge-only decision is marked provisional.
- Review identities include a digest of the reviewed answer, so repeated runs never share verdicts. Reviews are appended to a private JSONL file. Each line carries a digest and editing a line makes the file unreadable. Reviews never modify run records. Their outcome is attached as `review`, beside the deterministic `semantic`, and exports keep only the decision, method, status and rubric.
- `python3 -m benchmancer.review calibrate` runs a judge on [calibration.json](../benchmancer/calibration.json): correct, wrong, ambiguous, prompt-injection and partial answers with human labels.

Default runs make no external calls and stay reproducible.

## Migration and compatibility

- Records written by this version carry `scoring`. The fixture digest, `status` and `passed` are computed exactly as before. A recorded `scoring.strict` that disagrees with `passed` is rejected.
- Legacy rows have no `scoring`. `scoring.dimensions` derives only what the public fields prove and marks the rest unknown. For example, a legacy `invalid_json` has an unknown semantic result.
- `benchmancer.export` keeps a whitelisted `scoring` object. It excludes answers, review evidence, reviewer identities and unknown fields.
- Published runs stay immutable. A retrospective audit adds a `scoring.json` sidecar next to `scores.jsonl`. The sidecar is bound to the scores by the same fingerprint as `telemetry.json` and by the SHA-256 of `scores.jsonl`. Any edit to the scores invalidates it.
- The original report (`matrix_report`) prints the same bytes as before. Multidimensional results appear in the derived audit report and in the dashboard.

## Retrospective audit

On the machine that still holds the original run directories:

```bash
python3 -m benchmancer.audit classify results/2026-12-21/qwen4 --private /path/to/private/qwen4
python3 -m benchmancer.audit report results/2026-12-21/qwen4 results/2026-12-21/nemochonk-nano > results/2026-12-21/audit.md
```

`classify` replays each retained workflow trace through the unchanged grading loop using the recorded model responses and stored evidence. It fails if the replay does not reproduce the published strict verdict. Coding tasks use their recorded patch grade. Attempts without a private record are marked `public_only` and keep legacy dimensions. The sidecar stores only categorical outcomes, field finding labels and a SHA-256 of each private record. `report` needs only public files and is checked by CI.
