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
- `src/qwen4/gpu_engine.cu` resolves `TINTERO_QWEN4_KV`, `_KV_Q8` and `_KV_Q4`, but only when
  `attn_head_dim % 32 == 0`. It logs the result to stderr only when the mode is not F16 or
  elastic mapping is on. The service journal does not carry that line.
- Per-request timings expose `cache_n` and the expert upload and disk MiB, but no park,
  unpark, restore or tier events.

As a result, a run cannot show which KV mode or tier it used. The 2027-01-01 sweep is the
concrete case: its setting said `q8`, its label said `kvf16`, and the effective mode is unknown.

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
| `logits_trace` | optional and opt-in: a digest, or the top-k logits for the first N generated tokens, for parity gates |

## Requirements

- Report effective values, not echoed settings.
- No effect on generation, no extra synchronisation on the decode path, and counters that are
  updated at events that already happen.
- Stable names and units (MiB, ms), absent rather than guessed when unknown, and versioned in
  the engine `version` string.
- Tests in Tintero: a forced F16 fallback reports `kv=f16` with `kv_requested=q8_0`, and parking
  under memory pressure emits events that add up to the tier bytes.

## What Benchmancer would change afterwards (not part of this proposal)

Add the new keys to the manifest's engine allow-list in `longserve.py`. Check each arm's
effective state against its plan. Publish tier claims only from these fields. Any change to
`long*.py` changes the verifier's module digests, so older runs keep verifying with their own
release.
