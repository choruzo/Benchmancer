# Proposal · Native memory observability in Tintero

- Status: proposal for the Tintero maintainers. Nothing is implemented and no production service
  is touched.
- Motivation: [ADR 0001](../adr/0001-heterogeneous-memory-evaluation.md),
  [#33](https://github.com/choruzo/Benchmancer/issues/33)
- Reviewed source: Tintero 0.4.1, revision `01594f53`, Qwen4 native engine. Read only.

## Problem

Benchmancer reads `/metrics` → `engine` and per-request `timings`. For Qwen4, the engine's
`INFO` line reports slots, parking budget, MTP, context, system prefix and expert residency. It
does not report the KV format, where the KV lives, elastic mapping, PLE caches or restore
points:

- `src/qwen4/protocol.cpp` `ready()` prints no `kv=` field. The ik2 engine does print one.
- `src/qwen4/gpu_engine.cu` resolves `TINTERO_QWEN4_KV`, `_KV_Q8` and `_KV_Q4` when
  `attn_head_dim % 32 == 0`, which holds for the deployed model (256). It prints
  `Qwen4 KV cache: <mode> (…)` on stderr when the mode is not F16 or elastic mapping is on.
- `serve/server.py` sends the engine's stderr to `/dev/null` unless the config sets `log`, so that
  line is usually lost. `serve/doctor.py` (`_RE_KV`) can already parse it from a log.
- Per-request timings expose `cache_n` and the expert upload and disk MiB. Park and restore
  events exist only as stderr lines (`qwen4 prefix: parked_bytes=… restored_bytes=…`) under
  `TINTERO_QWEN4_BATCH_TRACE=1`. That switch also writes a line per decode and verify step, so it
  is unsuitable for latency runs. No structured field carries these events or the tier.

As a result, a run cannot show which KV mode or tier it used. The 2027-01-01 sweep is the
concrete case: its setting said `q8`, its label said `kvf16`, and the effective mode is unknown.

## Step 0 · No code change

On the dedicated benchmark instance only, set `log` in the Tintero config, and capture the file
with the run (or only its start-up lines). Benchmancer parses the KV line as `doctor.py` does.
That gives the effective KV mode, the mapped GiB and the elastic state at start-up. Setting
`TINTERO_QWEN4_PLE_STATS` adds PLE statistics in the same log, and `TINTERO_QWEN4_BATCH_TRACE`
adds park and restore bytes, though not for latency runs. Production is not touched.

## Proposed fields

These are additive and read-only. Existing clients ignore unknown keys.

**Engine block, at start and whenever the state changes:**

| Field | Meaning |
|---|---|
| `kv` | effective mode: `f16`, `q8_0` or `q4_0`, after any fallback |
| `kv_requested` | the requested mode, so a fallback is visible |
| `kv_mapped_mib`, `kv_reserved_mib` | KV bytes mapped and reserved in device memory |
| `kv_elastic` | `off` or `vmm` |
| `slot_park_mib` | already present. Add `slot_park_tier`: `host_pinned`, `host_pageable` or `disk` |
| `ple_vram_cache_mib`, `ple_host_mib`, `ple_row_cache_mib` | effective PLE budgets, 0 when disabled |
| `prefix_reuse`, `system_prefix_mib` | effective state of prefix reuse and the shared system prefix |

**Per request, in `timings` or the `/metrics` history:**

| Field | Meaning |
|---|---|
| `kv_restore` | `none`, `slot`, `checkpoint` or `system_prefix`, plus the token offset restored |
| `kv_park_events` | a list of `{direction, bytes, tier, ms}` while the request ran |
| `kv_tier_bytes` | the KV bytes in each tier at completion: `{vram, host, disk}` |
| `logits_trace` | optional and opt-in: a digest, or the top-k logits for the first N generated tokens, for parity gates. The existing `TINTERO_QWEN4_DUMP_LOGITS` covers only the last prompt position, writes one file that every request and slot overwrites, and disables the compact top-20 path for that prompt row. |

## Requirements

- Report effective values, not echoed settings.
- The state and event fields must not affect generation: no extra synchronisation on the decode
  path, and counters updated only at events that already happen. A logit trace may change the
  computation path, so both arms must enable it and an A/A check must show unchanged tokens.
- Stable names and units (MiB, ms), absent rather than guessed when unknown, and versioned in
  the engine `version` string.
- Tests in Tintero: a forced F16 fallback reports `kv=f16` with `kv_requested=q8_0`, and parking
  under memory pressure emits events that add up to the tier bytes.

## What Benchmancer would change afterwards (not part of this proposal)

Add the new keys to the manifest's engine allow-list in `longserve.py`. Check each arm's
effective state against its plan. Publish tier claims only from these fields. Any change to
`long*.py` changes the verifier's module digests, so older runs keep verifying with their own
release.
