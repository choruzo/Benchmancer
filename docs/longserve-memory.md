# LongServe heterogeneous-memory protocol (draft)

Design for [#33](https://github.com/choruzo/Benchmancer/issues/33). The rationale is in
[ADR 0001](adr/0001-heterogeneous-memory-evaluation.md). This document changes nothing in Tintero
and runs no inference. [memory-plan.sample.json](../examples/ls04/memory-plan.sample.json) is a
sample for review. It is not an approved plan, and no runner accepts it.

## Reference profile

| Item | Value |
|---|---|
| GPU | AMD Radeon AI PRO R9700, 31.9 GiB VRAM, **250 W configured power cap** read from `power1_cap` |
| Model | Qwen4 35B-A3B IQ3_XXS as served on 2027-01-01. The weights digest must be recorded before any run. |
| Engine | Tintero `qwen4-native`, server 0.4.1, HIP, 260,096-token context, 4 slots |
| Host | On 2027-01-01, swap was exhausted and about 10 GiB of RAM was available. RAM-tier arms need headroom that is checked before the window. |

The cap is a limit, not a measured draw. Any window records the cap read at start. If the cap
differs from 250 W, the run is not comparable with this profile.

## Factor catalogue and evidence today

A factor is evaluable only if the running backend reports its **effective** state natively. "Native
evidence today" refers to the `/metrics` engine block and per-request timings of Qwen4 0.4.1,
as recorded in the 2027-01-01 manifest.

| Factor | Tintero setting | Native evidence today | Status |
|---|---|---|---|
| KV cache in VRAM (baseline) | default | none: `kv` is not reported | unverified |
| KV quantisation Q8/Q4 | `TINTERO_QWEN4_KV`, `_KV_Q8`, `_KV_Q4` | none in `/metrics`. Start-up stderr only, not captured. The engine falls back to F16 when the head dimension is not a multiple of 32. | unverified |
| KV offload to RAM | `TINTERO_QWEN4_SLOT_PARK_MIB` (idle slots) | `slot_park_mib` budget only, with no per-request park events | partial: budget only |
| KV offload to NVMe | none found for Qwen4. `slot_disk_mib` is requested by the collector but not reported. | none | unsupported or unverified |
| Elastic KV mapping | `TINTERO_QWEN4_ELASTIC`, `_ELASTIC_KV` | none | unverified |
| Checkpoints and restore | `TINTERO_QWEN4_PREFIX*` | `cache_n` per request shows reuse, not the restore point or tier | partial: reuse only |
| Prefix reuse | `TINTERO_QWEN4_PREFIX` | `cache_n` | partial: reuse only |
| Shared system prefix | `TINTERO_QWEN4_SYSTEM_PREFIX_MIB` | `system_prefix` (the chunk size when enabled) | partial |
| PLE and embedding caches | `TINTERO_QWEN4_PLE_*` | none | unverified |
| Adaptive memory managers | `adaptive_rdna4`, elastic settings | none | unverified |
| Expert residency (context) | start-up placement | `experts_vram/ram/disk`, `expert_cache_mib`, per-request `expert_upload_mib` and `expert_disk_mib` | native |
| Concurrent sessions, shared prefix | `--parallel`, `cache_slots` | `cache_slots`, `active_slots`, queue counters | native for load, not for memory |

**KV placement in the 2027-01-01 sweep.** No native evidence identifies the KV format (F16 or Q8)
or its memory tier for that run. The service setting said `q8` and the profile label said `kvf16`.
Neither is evidence of the effective mode.

## Matched comparison rules

1. Change one factor. Both arms share the weights digest, tokenizer, template digest, rendered
   `messages_sha256` and `tokens_sha256`, sampling, reserve, context, slots, hardware, driver and
   power cap. Reuse the M10 launch-command check: the commands must be equal once the factor's
   own settings are removed.
2. Check the effective state. At start and after each block, read the backend's reported state
   and compare it with the arm's intended value. A mismatch or a missing field stops the
   comparison and marks it `unverified`. It is never silently relabelled.
3. Order. Run ABBA blocks per comparison, with one engine start per block, a fixed shuffle seed
   inside blocks, and the same seeds and instances in both arms. Repeats of a seed are not new
   samples.
4. The unit of analysis is the case instance: family × seed × depth, as in #31. Windows are
   reported separately and never pooled.
5. Use only a dedicated instance. Production is never reconfigured. Confirm no foreign traffic
   through the queue counters and the server's request totals (`history` must be `ok`).

## Metrics and gates

| Group | Metric | Rule |
|---|---|---|
| Correctness | strict and semantic pass, field F1, abstention, format, truncation | paired: McNemar exact on discordant instances, with a Newcombe interval on the difference |
| Equivalence | identical output text per instance | lossless factors: 100 % required (exact gate) |
| Logit parity | max abs and KL on top-k logits | lossless factors, only when the backend emits native traces. Otherwise `not_available`, never inferred from text. |
| Latency | TTFT, prefill tok/s, server decode tok/s, aggregate decode | paired median difference with bootstrap CI over instances |
| Memory | VRAM and GTT peak, server RSS and swap, host `MemAvailable` minimum | sampler peaks per block. Tier attribution only from native fields. |
| Energy | GPU J, Wh per valid request and per correct answer | only with sampler coverage `ok` and the #30 method. Configured cap stated. |
| Sessions | cross-session canaries (`foreign_canary`), history `ok` | any leak fails the comparison |
| Cancellation | prefill and decode cancel, then an immediate identical request | the follow-up output must equal the uncancelled baseline |
| Concurrency | per-session pass, Jain fairness, start skew | reported per load level |

Lossless factors (prefix reuse, checkpoints, parking, elastic mapping, system prefix) must pass
the equivalence gate before any latency or energy figure is published. Lossy factors (KV
Q8/Q4) have no parity gate. A quality difference is reported with its uncertainty and is not
called "no effect" when the interval is wide.

## Sample plan and cost

The [sample](../examples/ls04/memory-plan.sample.json) holds four comparisons. It assumes the
backend first exposes the evidence each one lists (see the
[observability proposal](proposals/tintero-memory-observability.md)).

| Comparison | Kind | Waves | Requests | Hours |
|---|---|---:|---:|---:|
| KV f16 → q8_0, 32K and 128K, `lookup`/`multi4`/`revision` | quality | 120 | 120 | 0.88 |
| Prefix reuse off → on, 2 turns, `agents`/`handoff` | parity | 80 | 160 | 0.67 |
| Slot park 0 → 8 GiB, 4 sessions × 2 turns | parity | 20 | 160 | 0.26 |
| System prefix off → on, 4 sessions | parity | 20 | 80 | 0.20 |
| **Total** (16 engine starts at ≈ 2 min) | | 240 | 520 | 2.54 (3.81 with 50 % margin) |

Assumptions: median TTFT of 7.4 s at 32K and 31.1 s at 128K, from the 2027-01-01 sweep, charged
once per concurrent session; 5 s padding and 2 s margin per wave. Ten seeds per cell is
exploratory. Certification needs at least 30 distinct seeds per cell and the Wilson gate
documented in LongServe.

## Prerequisites for a physical window

All of these need explicit operator approval for a specific window:

- A dedicated Tintero instance, separate from the production Qwen4 service, with its own port
  and no shared slots.
- Native reporting of every factor to be evaluated, already merged in Tintero and recorded in
  the manifest. Until then, only the factors marked *native* or *partial* can run, and only for
  the claims their evidence supports.
- Memory headroom checked before the window: VRAM free ≥ 1 GiB after load, `MemAvailable` above
  the RAM-tier budget plus 4 GiB, and server swap 0. Swap, limits, power cap and thermal
  protections are not changed to make room.
- The frozen plan's digests, the stop criteria in the sample, the review status, the expected
  request count and duration, and disk space, estimated at about 0.1 MB per wave plus 12.5 MB of
  corpus.
- Stop criteria: any safety incident or thermal pause, any server swap activity, VRAM headroom
  under 1 GiB, two consecutive invalid waves, or a parity-gate failure. A failure stops that
  comparison and keeps the record.

## Acceptance criteria for this design

- [x] Every factor has a status grounded in the evidence the backend reports today.
- [x] The matching, ordering and unit-of-analysis rules reuse M10 and LongServe without new
  dependencies.
- [x] Parity gates are distinct from quality comparisons, and energy is gated by validation.
- [x] The cost estimate, prerequisites and stop criteria are stated, and no run is authorised.
- [ ] Observability fields are agreed with Tintero. This is a separate proposal, not a change.
