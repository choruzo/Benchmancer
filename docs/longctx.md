# Long context and instruction following (longctx v1)

[Methodology](methodology.md) · [Source](../benchmancer/longctx.py)

This opt-in suite measures retrieval, reasoning over retrieved facts and instruction retention separately as the context grows. It is independent of the original Spanish suite and its ledger pilot. Spanish and English are a protocol dimension of their own, and the report never pools them.

## Fixtures

There are 22 base fixtures in [longctx.py](../benchmancer/longctx.py). Each one draws its facts from a seeded generator. The facts depend only on the seed and the fixture, never on language, length or depth. That includes the identifier of the source document. Questions state the expected value form: a letter, a name or a number. Percentage changes never fall exactly on a half, so rounding is unambiguous. Answers are JSON objects whose keys separate evidence from derived values. The keys are the same in both languages.

| Kind | Fixtures | What fails when it fails |
|---|---|---|
| `retrieval` | Access code, audit date, approver, room capacity | Finding one fact |
| `distractor` | Near-identical warehouse name, superseded code in a negation, the same metric for another year | Choosing the right fact among similar ones |
| `revision` | Price revisions placed out of order, policy in force on a date, cancelled and replaced purchase order | Resolving conflicting revisions |
| `aggregation` | Sum over four documents, counting incidents, listing projects of one owner, maximum among three | Gathering facts from several documents |
| `arithmetic` | Difference, percentage change, units × price, mean | Calculating from retrieved facts, which are also requested |
| `instruction` | Lowercase codes, a `fuente` key with the source document id, no `notas` key, an instruction changed in a later turn | Keeping an instruction given in an earlier turn |

Instruction fixtures are multi-turn conversations. The instruction comes first and the model acknowledges it. The documents and question follow. In the override fixture, the documents arrive in one turn and a new instruction and the question in the last one. The `fuente` key is requested only by the earlier instruction, never by the final question. That question lists the keys it needs without saying they are the only ones, so it never contradicts the instruction. Its absence is therefore an instruction failure. A wrong source identifier is a retrieval failure. Brackets around the identifier are accepted.

## Lengths and positions

The haystack consists of synthetic filler documents (maintenance, training, visits and similar) with unique identifiers. Their vocabulary never contains a needle value. Each filler document and identifier depends only on its index. A longer haystack therefore extends a shorter one, and the token count grows monotonically with `units`. Length is a number of filler documents (`units`). `calibrate` uses one server's tokenizer to find, for each language and target (4K, 16K, 32K, 64K, 128K and 256K), the largest unit count whose prompt fits `target - reserve`. It then keeps 97 % of that count as a margin for longer needles and multi-turn fixtures. A target that does not exceed the reserve is refused. Without `--targets`, calibration uses every standard target above the reserve. Rows record `suite_sha256`, pinned by a test. A target where even the minimum haystack does not fit is stored as `null`. Its variants are still reported, as `unsupported` with reason `calibration_no_fit`. Reuse the calibration file across models so every model receives identical logical input. Each attempt then records the prompt tokens counted by its own server. Token counting uses a chat-aware `/tokenize` when available, or llama.cpp `/apply-template` followed by `/tokenize`. Without either, both calibration and the per-attempt guard fall back to a character estimate recorded as `estimated`. Silent truncation is not inferred from an estimate. `run` refuses a `--max-tokens` that differs from the calibration reserve.

Retrieval, distractor and instruction fixtures sweep the key needle over depths 0.1, 0.5 and 0.9. Distractor needles sit a third of the haystack away. Revision, aggregation and arithmetic fixtures spread their needles evenly and are reported as `spread`. `positions` records the final index of every needle in the haystack.

## Outcomes

The primary category is the first that applies:

1. `unsupported`: the counted prompt plus the output reserve exceeds the context window. The window is declared with `--max-context` or read from `/props`. The request is never sent and does not count as an error.
2. `infrastructure`: the endpoint failed.
3. `context_limit`: the server rejected the request with an overflow message, such as one about context size or the maximum context length, or there was silent truncation. Other 4xx errors are `infrastructure`. Silent truncation means the server reported more than 5 % fewer prompt tokens than were counted, and the answer was wrong. Every truncated attempt is flagged with `truncated` and counted in the report, even when its answer passed.
4. `format`: not strict JSON, a requested key is missing, or there is a key that was not requested (checked after the instruction, so a forbidden `notas` key is an instruction failure). If a tolerant extractor would have found an object, its content grade is kept as a diagnostic (`tolerant`) and reported separately. A `length` finish adds `output_length`. It means the output reserve ran out, not the input window.
5. `instruction`: the instruction of an earlier turn was not followed. This takes precedence over content. The content grade is kept, and the report counts the instruction failures whose content was right.
6. `retrieval`: an evidence key is wrong.
7. `calculation`: the evidence is right, but a derived key is wrong.
8. `pass`.

Values are compared as in the [contracts suite](contracts.md#grading): numbers numerically, and strings without case or accent differences. In the lowercase and uppercase fixtures, case is the instruction under test. Retrieval of the code is judged without case there.

## Leakage

Tests check, for every fixture and language, that:

- Derived answers such as sums, differences, percentages, means and maxima do not appear in the prompt. Small numbers that also appear in filler dates and choices named in the question are exempt.
- Every string evidence value of the non-instruction fixtures appears in a needle and nowhere in the filler. The instruction fixtures reuse those generators and change only the case or add the source key.
- Facts do not change with language, length or depth, and change with the seed.

## Running

```bash
python3 -m benchmancer.longctx calibrate --url "$URL" --model "$MODEL" --targets 8192 16384 32768 \
  --reserve 4096 --out build-quality/longctx-units.json
python3 -m benchmancer.longctx run --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --units build-quality/longctx-units.json --out build-quality/longctx-a.jsonl
python3 -m benchmancer.longctx report build-quality/longctx-a.jsonl
```

`--max-tokens` is both the output reserve and `max_tokens`. The default is 4096. Use the same value in `calibrate --reserve`. `--langs`, `--only`, `--targets` and `--depths` select subsets. A full run is 22 fixtures × 2 languages × (3 depths for 11 sweep fixtures, 1 for the other 11) = 88 attempts per target.

The report has one section per model, label, settings and language. It includes:

- token accounting for each target: units, counted token range, counting method and truncated attempts;
- outcomes by category;
- pass rate by kind and length;
- the position sweep of the key needle.

## Limitations

- The documents are synthetic and repetitive. Real long-context work involves code and prose with more ambiguity.
- Calibration uses one tokenizer. Another tokenizer can make the same logical input longer, and such inputs are reported as unsupported rather than trimmed.
- Silent truncation is inferred from the server's `prompt_tokens`. A server that does not report usage cannot be checked this way.
