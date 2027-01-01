# Offline exact-tokenizer codec (Tintero)

`benchmancer.tintero_codec` gives the LongServe renderers the exact token ids a
Tintero server would return, without any server. A worker process builds the
tokenizer and the chat template from the GGUF metadata with Tintero's own
`gguf_frontend`. It answers `text()`, `decode()` and `chat()` through Tintero's
own `Service.tokenize` / `Service.detokenize` (`chat_prompt` + `render_ids`),
bound to a minimal service object. The requests are the ones `longhttp.Client`
sends:

- `text()`: `content` with `parse_special: false`.
- `chat()`: the client options (`model`, `temperature: 0`, `reasoning_effort`,
  `loop_guard: false`) plus `messages`, including the Inkling suffix rule of
  `Client.configure`.

```sh
PY=<tintero-src>/.venv/bin/python            # has jinja2 and regex
ARGS="--tintero-src <tintero-src> --config <server-config.json> --model qwen4 --python $PY --corpus <sources.json>"
python3 -m benchmancer.tintero_codec render-ls02   $ARGS --plan examples/ls02/ls02-eval.json
python3 -m benchmancer.tintero_codec drift-ls02    $ARGS --plan examples/ls02/ls02-es.json
python3 -m benchmancer.tintero_codec render-ladder $ARGS --plan examples/ls03/ls03-eval.json
python3 -m benchmancer.tintero_codec check-run     $ARGS <closed-run-dir> [--limit N]
python3 -m benchmancer.tintero_codec bench         $ARGS <closed-run-dir>
python3 -m benchmancer.tintero_codec check-tree --tintero-src <tintero-src> --config <server-config.json> --python $PY
```

`render-ls02`, `drift-ls02` and `render-ladder` call the unchanged
`ls02_analysis.render`, `ls02_analysis.language_drift` and `ladder.render`, so
no pinned module or freeze changes.

## Model and configuration

- `--config` is the server's run config, read as the server reads it (UTF-8 with
  an optional BOM, `maya_names.env_in` normalisation). It must serve the embedded
  tokenizer (`tokenizer_from_model`). Its `reasoning_effort` becomes the default
  level (`checked_config_effort`). Its `MAYA_PROMPT_MEMO`/`MAYA_TURN_TRACE` are
  applied, as `serve.server.main` does; `--prompt-memo on|off` overrides them.
- The model is the config's `cwd` / `args --model`, resolved as the server
  resolves it. `--gguf` is optional; when given, it must be the same file.
  Otherwise every mode stops with `model_matches_config is false` and exit
  status 2. Paths are compared internally and never printed. Reports carry
  `model_matches_config` and `gguf_header_sha256` (the GGUF header and metadata
  block).
- Without a config the server's defaults apply: effort `auto`, model name
  `inkling-2-mini`. LongServe always sends `reasoning_effort`, so the default
  level never applies to its requests.

## Inkling suffix

`longhttp.Client.configure` appends `<|message_model|><|content_text|>` to
`chat()` ids when the engine kind reported by `/metrics` is `ik2` and the
request effort is `none` or `0`. Tintero's own `Service.prepare` decides from
the chat template instead. Offline there is no `/metrics`:

- `--engine-kind` plays its role.
- By default it is inferred from the template (`ik2` for Inkling's template).
- Reports state which source was used.
- Other levels (`low`, `medium`, `high`, …) never add the suffix.
- A numeric level in a request is refused by Tintero itself, as the server's
  400 would be.
- Special-token text inside a message stays text. The suffix is still appended
  exactly once.

`check-run` requires the run's recorded `rendered_suffix_ids` to match.

## check-run: full versus partial

The request ids implied by the run's plan and the ids in `cases.jsonl` must
correspond exactly.

- Duplicates, records outside the plan and empty runs are always refused (exit
  status 2).
- Missing records are refused for a full check.
- `--limit N` renders only the first N recorded requests in plan order and
  reports `scope: "partial (limit N of M)"`. Only `scope: "full"` with every
  case matching reports `certified: true`.
- Run it with the collector release that produced the run, since its `longcases`
  renders the cases.

## Isolation and its limits

Tintero is imported only in the worker, never in the calling process:

- The worker runs as `python -I -B`: no bytecode is written, and neither user
  site nor `PYTHON*` variables are used.
- It gets a minimal environment, and a fresh scratch directory as working
  directory, `HOME`, `TMPDIR` and `XDG_CACHE_HOME`.
- The caller's `os.environ`, `sys.path` and `sys.modules` are untouched. Threads,
  signal handlers, logging handlers, atexit callbacks, environment changes and
  `sys.path` entries created by the import stay in the worker and are reported
  as `import_side_effects`.

Before the import, the worker installs an audit hook that refuses:

- socket creation and name resolution (`NetworkRefused`);
- process creation: subprocess, `os.system`, exec, spawn, fork (`ProcessRefused`);
- any file write, creation, rename, deletion or metadata change (`WriteRefused`).

Audit hooks cannot be removed, which is why the hook lives in a disposable
process.

After the worker ends, the codec checks:

- the whole Tintero tree, by `lstat` of every entry: added, removed or changed
  entries, `.pyc` counted apart;
- the GGUF and the config (size, mtime, ctime);
- that the scratch directory is still empty.

Any difference makes `integrity.ok` false and the exit status 3. A service that
writes into its own tree while the codec runs would show up here too.

This is a **Python-level guard, not OS isolation**. C extensions, raw system
calls and anything not routed through Python's audit events are not covered.
For real isolation, run the whole command with the network removed, or the
tree mounted read-only. Options:

- a network namespace with no interfaces: `sudo unshare --net -- sudo -u "$USER" <command>`,
  or a systemd unit with `PrivateNetwork=yes`. Unprivileged `unshare -rn` is not
  permitted on every host.
- an owner-matched firewall rule that rejects the user's outgoing traffic;
- a read-only bind mount of the Tintero tree.

## Provenance

Every report's `codec` block includes:

- the Tintero `REVISION`;
- sha256 of every module file loaded from the Tintero tree, with an aggregate
  digest, and of `jinja2` and `regex` with their versions;
- sha256 of all `tokenizer.ggml.*` metadata, plus vocabulary, merge and token-type
  counts, the pre-tokenizer and Tintero's own vocabulary fingerprint, checked
  against a second, independent read;
- sha256 of the chat template, of the literal set and of the GGUF header;
- the effective settings and their sha256: request options, default level, the
  template kwargs a request gets, prompt memo, turn trace, engine kind and its
  source, suffix, `max_context`, `model_matches_config`.

It contains no paths or file names.

## Validation

Re-rendering the 125 requests of the LS-01 sweep, collected with v0.2.0 through
the server's `/tokenize`, with the v0.2.0 renderer gave 125/125 on all three
checks: `messages_sha256`, `prompt_n` and `tokens_sha256`. The result holds with
the prompt memo on and off, and with the current `longcases`. Negative controls
are detected as mismatches: a different effort in `chat()`, or `parse_special`
on in `text()`.

## Timing (LS-01 run, 125 requests, 6.27M prompt tokens in total)

`bench` separates:

- the load: import, then `gguf_frontend` (GGUF metadata, tokenizer and template),
  timed again piece by piece;
- the wall time of `Renderer.prepare` for all cases;
- the codec round trips;
- the time inside Tintero, split into template rendering and encoding.

One host, one run:

| memo | phase | wall s | codec round trip s | inside Tintero s | template render s | encode s | pipe/JSON s | renderer Python s |
|---|---|---|---|---|---|---|---|---|
| on | cold | 4.12 | 3.18 | 2.58 | 0.05 | 2.54 | 0.59 | 0.95 |
| on | warm | 3.85 | 2.90 | 2.29 | 0.04 | 2.25 | 0.60 | 0.95 |
| off | cold | 3.96 | 3.02 | 2.44 | 0.06 | 2.38 | 0.58 | 0.94 |
| off | warm | 3.81 | 2.87 | 2.28 | 0.05 | 2.24 | 0.59 | 0.94 |

- **Load**, in a fresh worker: 0.63–0.65 s end to end. That is 0.04 s for the
  import and 0.23–0.24 s for `gguf_frontend`. Timed again apart: metadata 0.08 s,
  tokenizer 0.12–0.13 s, template 0.015 s.
- **Calls per pass**: 375 `chat`, 4,754 `text`, 524 `decode`.
- **Cold encode**, fresh worker, unseen text: 556K characters (174K tokens) take
  0.066 s; repeated, 0.016 s.

Why so fast for a pure-Python BPE:

- The `qwen4` pre-tokenizer uses `ignore_merges`. A piece that is a whole
  vocabulary entry is emitted without BPE, and most are.
- Pieces are split by the C `regex` module and memoised (up to ~300K pieces).
- Segments over 2,048 characters are kept in an LRU (~1M tokens).
- The renderer caches each corpus section's ids.

The prompt memo makes little difference here, because whole-prompt encoding is
already dominated by cached lookups. Cold and warm differ little, because the
caches fill within the first few cases.

## Tests

`tests/test_tintero_codec.py` uses a fake Tintero tree. It covers:

- wiring;
- config normalisation and defaults;
- refusals, including the GGUF/config mismatch in every CLI mode;
- provenance;
- isolation of the caller;
- reported import side effects;
- no bytecode, and tree-change detection;
- the audit guard;
- the Inkling suffix combinations;
- strict `check_run` for duplicates, missing, extra and empty runs, partial
  versus full, and mismatches.

With `BENCHMANCER_TINTERO_SRC`, `BENCHMANCER_TINTERO_PYTHON` and
`BENCHMANCER_TINTERO_CONFIG` or `BENCHMANCER_TINTERO_GGUF` set, it also checks
the real frontend. Optional variables add more:

- `BENCHMANCER_TINTERO_RUN` and `BENCHMANCER_TINTERO_CORPUS`: re-render a closed
  run;
- `BENCHMANCER_TINTERO_INKLING_GGUF`: levels and engine kinds on a real Inkling
  template.
