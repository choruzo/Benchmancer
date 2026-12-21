# Structured output and tool-calling suite (contracts v1)

[Methodology](methodology.md) · [Multidimensional scoring](scoring.md) · [Source](../benchmancer/contracts.py)

This opt-in suite measures whether a model honours an output contract, independently of domain reasoning. It never runs as part of the 50-task benchmark and does not change any strict score. Its rows carry `suite: "contracts"`, `version: 1` and `suite_sha256`, a digest of every fixture, request and oracle input. A test pins the digest, so any change to v1 fails CI until the version is bumped.

## Fixtures

The suite has 22 fixtures in [contracts.py](../benchmancer/contracts.py). Each one is an easy extraction or calculation paired with a demanding schema.

| Category | Fixtures | What the schema demands |
|---|---:|---|
| `nested` | 3 | Nested objects, arrays of objects and totals in integer cents |
| `enum` | 2 | Closed enumerations and a `const` version |
| `types` | 2 | Integer, number, string with leading zeros, booleans, nullable fields |
| `arrays` | 3 | Unique, sorted, fixed-length, two-dimensional and empty arrays |
| `optional` | 2 | Omit an unknown optional field. Use null for a required nullable field |
| `closed` | 2 | `additionalProperties: false` with distracting data in the source |
| `unicode` | 3 | Backslashes, quotes, newline and tab escapes, CJK, emoji, patterns |
| `tool_args` | 3 | Complex function arguments with nested arrays, enums and multi-line content |
| `control` | 2 | Flat one-field schemas as an easy baseline |

The validator in [schema.py](../benchmancer/schema.py) supports a strict subset of JSON Schema: `type`, `properties`, `required`, `additionalProperties`, `items`, `minItems`, `maxItems`, `uniqueItems`, `enum`, `const`, `minimum`, `maximum`, `minLength`, `maxLength` and `pattern`. It rejects any other keyword in a fixture, so a fixture cannot claim a constraint that goes unchecked. Booleans are never numbers. `2.0` is an integer, as in the specification.

`python3 -m benchmancer.contracts check` verifies offline that each reference answer passes its schema, the semantic oracle and the free-text oracle.

## Configurations

Every fixture runs in up to four modes. The task text is identical in all of them.

| Mode | Request | Graded text |
|---|---|---|
| `prompt` | Schema written in the prompt | `message.content` |
| `schema` | Same prompt plus `response_format: {type: json_schema, strict: true}` | `message.content` |
| `tool` | Same data as the arguments of one forced function call (`tool_choice`) | The call's `arguments` |
| `free` | Same task answered in natural language, with the list of requested data but no schema | `message.content` |

Pass `--capabilities json_schema tools tool_choice` to declare the features the backend supports, or `--probe` to send three tiny requests and record which are accepted. If a feature is not declared or the probe was rejected, its mode is recorded as `unsupported` without calling the model. A runtime HTTP 4xx becomes `unsupported` with reason `backend_rejected`. Neither counts as a model failure. `accepted` means only that the server did not refuse the parameter, not that it enforced the schema. Each row records the settings and capability map. Without `tool_choice`, the tool mode relies on the instruction alone.

## Grading

Three outcomes are graded independently.

1. **Syntax.** `json.loads` on the raw text. There is no unboxing, fence removal or repair. When the strict parse fails, the [M02 normalizer](scoring.md#format-normalization-normalization-v1) records whether an object could have been extracted (`diagnostics.recoverable`). That value is never credited.
2. **Schema.** `schema.errors` lists every violation path and keyword.
3. **Semantics.** A fact oracle compares each expected leaf value with the answer and never reads the schema. Numbers compare numerically, so `"12"` and `12` agree. Strings compare after removing accents, case folding and collapsing whitespace. Booleans accept `true`, `false`, `sí` and `no`. Facts expected to be absent pass when the field is absent or null. The escaping and Unicode fixtures compare exactly after NFC. Extra keys are a schema matter only.

So a string `"12"` for an integer is a schema failure with correct semantics, and a well-typed wrong value is a semantic failure with a valid schema.

The primary outcome is the first failure in this order: `unsupported`, `infrastructure`, `tool_invocation_failure` (`no_call`, `wrong_tool` or `multiple_calls`), `invalid_json`, `schema_failure`, `semantic_failure` and finally `pass`. The report shows syntax, schema and semantic pass rates as separate columns over scored attempts, plus `strict` when all three pass. A `length` finish adds `output_length` to the reasons.

The free mode uses a weaker presence oracle. Each expected number must appear among the numbers in the text, with Spanish thousands and decimal separators accepted. Each expected string must appear after folding. Booleans and nulls are `not_assessable` and excluded. The paired table compares semantic success with and without a contract on the same fixture.

## Running

```bash
python3 -m benchmancer.contracts check
python3 -m benchmancer.contracts run --url "$URL" --model "$MODEL" --label "$CONFIG" --probe \
  --out build-quality/contracts-a.jsonl
python3 -m benchmancer.contracts report build-quality/contracts-a.jsonl
```

Defaults are `temperature 0` and `max_tokens 2048`. Pass `--effort low` to send `reasoning_effort`. Mode order rotates between fixtures. Output files are created exclusively and never appended. Three infrastructure errors stop the run. Rows keep the raw text in `raw` for private audit. `contracts.public(row)` drops it for export.

## Limitations

- The suite measures contract adherence on easy content. It does not estimate reasoning ability.
- Native structured output depends on the engine's grammar or constrained decoding. Compare modes within one backend. Do not compare one model's `schema` mode with another engine's `prompt` mode.
- The free-text oracle checks presence, not association. A text that lists the correct values in the wrong roles can pass.
