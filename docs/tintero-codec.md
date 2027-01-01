# Offline exact-tokenizer codec (Tintero)

`benchmancer.tintero_codec` gives the LongServe renderers the exact token ids a
Tintero server would return, without any server. It builds the tokenizer and the
chat template from the GGUF metadata with Tintero's own `gguf_frontend`, and
answers `text()`, `decode()` and `chat()` through Tintero's own
`Service.tokenize` / `Service.detokenize` (`chat_prompt` + `render_ids`) bound
to a minimal service object. The requests are the ones `longhttp.Client` sends:
`content` with `parse_special: false` for `text()`, and the client options
(`model`, `temperature: 0`, `reasoning_effort`, `loop_guard: false`) plus
`messages` for `chat()`, including the Inkling suffix rule of
`Client.configure`.

- Only the standard library is imported by Benchmancer; Tintero is imported from
  `--tintero-src` and needs its environment (`jinja2`, `regex`). Run it with that
  environment's Python.
- `--gguf` is opened for its metadata only (use the first shard of the served
  model). `--config` is the server's run config: it must serve the embedded
  tokenizer (`tokenizer_from_model`) and supplies the default reasoning level.
  Neither file is copied anywhere; reports contain no paths.
- Every call runs with sockets disabled. Any attempt to connect raises
  `NetworkRefused`.

```sh
PY=<tintero-src>/.venv/bin/python
ARGS="--tintero-src <tintero-src> --gguf <model.gguf> --config <server-config.json> --model qwen4 --corpus <sources.json>"
$PY -m benchmancer.tintero_codec render-ls02   $ARGS --plan examples/ls02/ls02-eval.json
$PY -m benchmancer.tintero_codec drift-ls02    $ARGS --plan examples/ls02/ls02-es.json
$PY -m benchmancer.tintero_codec render-ladder $ARGS --plan examples/ls03/ls03-eval.json
$PY -m benchmancer.tintero_codec check-run     $ARGS <closed-run-dir>
```

`render-ls02`, `drift-ls02` and `render-ladder` call the unchanged
`ls02_analysis.render`, `ls02_analysis.language_drift` and `ladder.render` with
this codec, so the pinned modules and freezes do not change. `check-run`
re-renders every case of a closed LongServe run and compares `messages_sha256`,
`prompt_n` and `tokens_sha256` with its `cases.jsonl`; run it with the collector
release that produced the run.

Validation: re-rendering the 125 requests of the LS-01 sweep (collected with
v0.2.0 through the server's `/tokenize`) with this codec and the v0.2.0 renderer
matched 125/125 `messages_sha256`, 125/125 `prompt_n` and 125/125
`tokens_sha256`, with and without Tintero's prompt memo. Negative controls
(a different reasoning level in `chat()`, or `parse_special` on in `text()`)
are detected as mismatches.

Tests: `tests/test_tintero_codec.py` runs a fake Tintero tree and the socket
guard in CI. With `BENCHMANCER_TINTERO_SRC`, `BENCHMANCER_TINTERO_GGUF` (and
optionally `BENCHMANCER_TINTERO_CONFIG`, `BENCHMANCER_TINTERO_RUN`,
`BENCHMANCER_TINTERO_CORPUS`) it also checks the real frontend.
