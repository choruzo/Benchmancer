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
- `check-run` and `bench` require `--config`. The render gates accept a bare
  `--gguf` for exploratory use. Nothing rendered that way can be certified: the
  real service cannot start without a config, so this path only mirrors the
  defaults Tintero's code applies to a missing field (effort `auto`, model name
  `inkling-2-mini`). LongServe always sends `reasoning_effort`, so the default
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

- These are always refused, with exit status 2:
  - duplicate request ids;
  - records outside the plan;
  - empty runs;
  - records or manifests that are not JSON objects or repeat a key, since a
    repeated key would hide a recorded value.
- Missing records are refused for a full check.
- `--limit N` (N ≥ 1) renders only the first N recorded requests in plan order
  and reports `scope: "partial (limit N of M)"`.
- `certified: true` requires all four conditions, each reported in
  `certification`:
  - `scope_full`;
  - `all_cases_match`;
  - `model_matches_config`;
  - `integrity_ok`, the before/after check of a closed codec.

  `--no-integrity-check` therefore never certifies. The exit status is 0 only
  for a certified run.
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

Before the import, the worker installs an audit hook and a few stubs. The
hook cannot be removed, which is why it lives in a disposable process.
`GUARDED` in the module lists everything the worker refuses.

| Category | Refused | Error |
|---|---|---|
| network | every `socket.*` audit event, including `_socket.socket()`, connect, bind, `getaddrinfo` and `gethostbyname` | `NetworkRefused` |
| processes | `subprocess.Popen`, `os.system`, `os.posix_spawn`, `os.spawn*`, `os.exec*`, `os.fork`, `os.forkpty`, `pty.spawn`; `_posixsubprocess.fork_exec` is replaced by a stub, which covers multiprocessing's spawn | `ProcessRefused` |
| files | `open`/`os.open` for writing, `os.mkdir`, rename/replace, remove, rmdir, chmod, chown, utime, truncate, link, symlink, xattrs, `shutil` copies, moves and archives, `sqlite3.connect`; `_dbm.open` and `_gdbm.open` are replaced by stubs | `WriteRefused` |
| foreign code | `ctypes.dlopen`, `ctypes.dlsym`, `ctypes.call_function` | `ForeignCodeRefused` |

The worker imports `ctypes` before the hook, because Tintero imports it at
module level for GPU telemetry that the tokenizer never calls. That import opens
the interpreter's own symbols. After it, any library load, symbol lookup or
foreign call is refused.

Threads started by Tintero code run under the same hook. The worker ignores
SIGINT, so Ctrl-C is handled by the caller, which stops the worker. An
interrupt or `SystemExit` raised inside Tintero is returned as a redacted error
and never as a traceback.

Not covered:

- C extensions doing their own I/O, or the `regex` and `_ctypes` internals;
- memory writes through ctypes objects that already exist (`from_address`,
  `ctypes.cdata`), because no library can be loaded or called;
- anonymous or file-backed `mmap`;
- signals sent with `os.kill`;
- raw system calls;
- writes to descriptors that were already open: the worker's stdout pipe and
  stderr;
- `os.mkfifo` and `os.mknod`, which raise no audit event.

After the worker ends, the codec checks:

- the whole Tintero tree, by `lstat` of every entry: added, removed or changed
  entries, `.pyc` counted apart;
- the GGUF and the config (size, mtime, ctime);
- that the scratch directory is still empty. It is removed on every path,
  including a worker that never started.

Any difference makes `integrity.ok` false and the exit status 3. A service that
writes into its own tree while the codec runs would show up here too.

This is a **Python-level guard, not OS isolation**. Anything outside the audit
events and the stubs listed above is not covered.
For real isolation, run the whole command with the network removed, or the
tree mounted read-only. Options:

- a network namespace with no interfaces: `sudo unshare --net -- sudo -u "$USER" <command>`,
  or a systemd unit with `PrivateNetwork=yes`. Unprivileged `unshare -rn` is not
  permitted on every host.
- an owner-matched firewall rule that rejects the user's outgoing traffic;
- a read-only bind mount of the Tintero tree.

## Errors and redaction

Every error text is redacted before it is printed:

- in the worker: messages, including interrupts, and the probe's error;
- on the worker's stderr: it is captured and re-emitted redacted line by line,
  which covers anything Tintero prints at import and the optional
  `BENCHMANCER_TINTERO_DEBUG` traceback;
- in the CLI: missing `--config`, `--corpus`, run directory or `--python`, and
  refusals. A config with a field of the wrong type, such as `args`, `cwd`,
  `env`, `model_name` or `reasoning_effort`, is a usage error with exit status 2.

Redaction removes:

- every absolute path;
- every `*.gguf` name;
- the Tintero root, the GGUF, the config and the interpreter, as given and as
  resolved;
- the GGUF's basename as given and as resolved, with or without an extension
  and through symlinks;
- the config's model value;
- every path-like string value of the config.

Known secrets are also removed in their JSON-escaped, `repr`, `unicode_escape`
and UTF-8 bytes-`repr` forms. Matching ignores case.

How a secret is replaced depends on its shape:

- Paths, and names that contain `.`, `-`, `_` or a digit or are 8 or more
  characters long, are replaced wherever they occur, including next to `-tmp`,
  `_x` or a leading `.`.
- Only short, word-like names such as `model` are matched as whole tokens, so
  `model_matches_config` survives. An escaped `\n`, `\t` or `\r` before such a
  name still counts as a boundary.

With that, Tintero's own frontend errors, such as "missing
tokenizer.chat_template" or "not a GGUF file", do not show the weights name.

Limitation: redaction works on text. A secret in another encoding, or split
across lines, can still leak a fragment, for example a bytes repr with `\x`
escapes or a path broken by wrapping. The known forms above are covered.

A model name (`model_name`, `--model`) that looks like a path or a file name is
shown in `effective` as `<redacted sha256:…>`. The real value is still sent in
the requests.

If a caller interrupts a call between its request and its reply (a
`KeyboardInterrupt` caught by library code), the codec is marked `poisoned`:

- every further call raises `WorkerError`;
- `close()` kills the worker without a handshake, because a stale reply may
  still be in the pipe;
- the integrity check reports `poisoned: true` and `ok: null` (unknown, since
  the worker's refusal log was not collected), so nothing is certified.

The tree, the GGUF and the config are still compared and reported. The CLI
turns Ctrl-C into exit status 130 after closing.

Each answer from the worker has a deadline, `--timeout` (600 s by default). A
silent worker is stopped and reported as `WorkerError`.

## Provenance

Every report's `codec` block includes:

- the Tintero `REVISION`;
- sha256 of every module file loaded from the Tintero tree, with an aggregate
  digest;
- for `jinja2`, `markupsafe` and `regex`: a digest over every file of the
  package, plus its version;
- the worker interpreter's implementation, version and cache tag;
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
- the time inside Tintero, split into the Jinja template render, the rest of
  `Service.tokenize` (`chat_prompt`, `mark_literals` and encoding) and
  `detokenize`.

One host, one run:

| memo | phase | wall s | codec round trip s | inside Tintero s | template render s | tokenize without render s | detokenize s | pipe/JSON s | renderer Python s |
|---|---|---|---|---|---|---|---|---|---|
| on | cold | 4.26 | 3.28 | 2.65 | 0.05 | 2.56 | 0.04 | 0.64 | 0.98 |
| on | warm | 4.00 | 3.02 | 2.38 | 0.06 | 2.29 | 0.03 | 0.64 | 0.98 |
| off | cold | 4.31 | 3.31 | 2.64 | 0.06 | 2.54 | 0.04 | 0.67 | 1.00 |
| off | warm | 4.17 | 3.17 | 2.51 | 0.07 | 2.41 | 0.03 | 0.66 | 1.00 |

Every pass is certified.

- **Load**, in a fresh worker: 0.65–0.68 s end to end. That is 0.04 s for the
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
  versus full, and mismatches;
- certification conditions, duplicate keys, non-object lines and limits;
- redaction on every error path, with secret-named files, including the debug
  traceback;
- scratch cleanup, including a missing interpreter and a broken protocol;
- the worker timeout.

With `BENCHMANCER_TINTERO_SRC`, `BENCHMANCER_TINTERO_PYTHON` and
`BENCHMANCER_TINTERO_CONFIG` or `BENCHMANCER_TINTERO_GGUF` set, it also checks
the real frontend. Optional variables add more:

- `BENCHMANCER_TINTERO_RUN` and `BENCHMANCER_TINTERO_CORPUS`: re-render a closed
  run;
- `BENCHMANCER_TINTERO_INKLING_GGUF`: levels and engine kinds on a real Inkling
  template.
