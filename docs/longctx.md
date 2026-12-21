# Long context and instruction following (longctx v1)

[Methodology](methodology.md) · [Source](../benchmancer/longctx.py)

This opt-in suite measures retrieval, reasoning over retrieved facts and instruction retention separately as the context grows. It is independent of the original Spanish suite and its ledger pilot. Spanish and English are a protocol dimension of their own, and the report never pools them.

## Fixtures

There are 22 base fixtures in [longctx.py](../benchmancer/longctx.py). Each one draws its facts from a seeded generator. The facts depend only on the seed and the fixture, never on language, length or depth. Answers are JSON objects whose keys separate evidence from derived values. The keys are the same in both languages.

| Kind | Fixtures | What fails when it fails |
|---|---|---|
| `retrieval` | Access code, audit date, approver, room capacity | Finding one fact |
| `distractor` | Near-identical warehouse name, superseded code in a negation, the same metric for another year | Choosing the right fact among similar ones |
| `revision` | Price revisions placed out of order, policy in force on a date, cancelled and replaced purchase order | Resolving conflicting revisions |
| `aggregation` | Sum over four documents, counting incidents, listing projects of one owner, maximum among three | Gathering facts from several documents |
| `arithmetic` | Difference, percentage change, units × price, mean | Calculating from retrieved facts, which are also requested |
| `instruction` | Lowercase codes, a `fuente` key with the source document id, no `notas` key, an instruction changed in a later turn | Keeping an instruction given in an earlier turn |

Instruction fixtures are multi-turn conversations. The instruction comes first and the model acknowledges it. The documents and question follow. In the override fixture, the documents arrive in one turn and a new instruction and the question in the last one.

## Lengths and positions

The haystack consists of synthetic filler documents (maintenance, training, visits and similar) with unique identifiers. Their vocabulary never contains a needle value. Length is a number of filler documents (`units`). `calibrate` uses one server's tokenizer to find, for each language and target (4K, 16K, 32K, 64K, 128K and 256K), the largest unit count whose prompt fits `target - reserve`. It keeps a 3 % margin. Reuse the calibration file across models so every model receives identical logical input. Each attempt then records the prompt tokens counted by its own server. Token counting uses a chat-aware `/tokenize` when available, or llama.cpp `/apply-template` followed by `/tokenize`. Without either, calibration falls back to a character estimate and records it as `estimated`.

Single-needle fixtures sweep the key needle over depths 0.1, 0.5 and 0.9. Distractor needles sit a third of the haystack away. Multi-needle fixtures spread their needles evenly and are reported as `spread`.

## Outcomes

The primary category is the first that applies:

1. `unsupported`: the counted prompt plus the output reserve exceeds the context window. The window is declared with `--max-context` or read from `/props`. The request is never sent and does not count as an error.
2. `infrastructure`: the endpoint failed.
3. `context_limit`: the server rejected the request as too long, or silent truncation. Silent truncation means the server reported fewer prompt tokens than were counted, by more than 5 %, and the answer was wrong.
4. `format`: not strict JSON, or a requested key is missing. If a tolerant extractor would have found an object, its content grade is kept as a diagnostic (`tolerant`) and reported separately. A `length` finish adds `output_length`. It means the output reserve ran out, not the input window.
5. `instruction`: the instruction of an earlier turn was not followed.
6. `retrieval`: an evidence key is wrong.
7. `calculation`: the evidence is right, but a derived key is wrong.
8. `pass`.

Values are compared as in the [contracts suite](contracts.md#grading): numbers numerically, and strings without case or accent differences. In the lowercase and uppercase fixtures, case is the instruction under test. Retrieval of the code is judged without case there.

## Leakage

Tests check, for every fixture and language, that:

- Derived answers such as sums, differences, percentages, means and maxima do not appear in the prompt. Small numbers that also appear in filler dates and choices named in the question are exempt.
- Every string evidence value appears in a needle and nowhere in the filler.
- Facts do not change with language, length or depth, and change with the seed.

## Running

```bash
python3 -m benchmancer.longctx calibrate --url "$URL" --model "$MODEL" --targets 4096 16384 32768 \
  --reserve 4096 --out build-quality/longctx-units.json
python3 -m benchmancer.longctx run --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --units build-quality/longctx-units.json --out build-quality/longctx-a.jsonl
python3 -m benchmancer.longctx report build-quality/longctx-a.jsonl
```

`--max-tokens` is both the output reserve and `max_tokens`. The default is 4096. Use the same value in `calibrate --reserve`. `--langs`, `--only`, `--targets` and `--depths` select subsets. A full run is 22 fixtures × 2 languages × (3 depths for 11 sweep fixtures, 1 for the other 11) = 88 attempts per target.

The report has one section per model, label, settings and language. It includes:

- token accounting for each target: units, counted token range and counting method;
- outcomes by category;
- pass rate by kind and length;
- the position sweep of the key needle.

## Limitations

- The documents are synthetic and repetitive. Real long-context work involves code and prose with more ambiguity.
- Calibration uses one tokenizer. Another tokenizer can make the same logical input longer, and such inputs are reported as unsupported rather than trimmed.
- Silent truncation is inferred from the server's `prompt_tokens`. A server that does not report usage cannot be checked this way.
