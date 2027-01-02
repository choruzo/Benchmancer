# LongServe heterogeneous-memory protocol (draft)

This is the design for [#33](https://github.com/choruzo/Benchmancer/issues/33); the rationale is in
[ADR 0001](adr/0001-heterogeneous-memory-evaluation.md). It changes nothing in Tintero and runs no
inference. [memory-plan.sample.json](../examples/ls04/memory-plan.sample.json) is a sample for
review. It is not an approved plan, and no runner accepts it.

Statements about Tintero come from a read-only review of the deployed source tree: revision
`01594f53`, server 0.4.1. The running binary's digest was not compared with that tree, so
behaviour predicted from the source is labelled as such.

## Reference profile

| Item | Value |
|---|---|
| GPU | AMD Radeon AI PRO R9700, 31.9 GiB VRAM, **250 W configured power cap** read from `power1_cap` |
| Model | Qwen4 35B-A3B IQ3_XXS as served on 2027-01-01. The attention head dimension is 256 (`qwen4exp.attention.key_length`). The weights digest must be recorded before any run. |
| Engine | Tintero `qwen4-native`, HIP, 260,096-token context |
| Production settings | `KV=q8`, `BATCH=4`, `PREFIX=1`, `MTP=1` with 3 steps, `PLE_VRAM_CACHE_MIB=512`. On Linux, elastic KV mapping switches itself on when VMM is supported and either `BATCH>1` or the full KV exceeds 128 MiB. At 260K context the KV exceeds 128 MiB, so elastic mapping is on even with `BATCH=1`. |
| Host | On 2027-01-01, swap was exhausted and about 10 GiB of RAM was available. |

The cap is a limit, not a measured draw. Each block records the cap it reads at its start. If the
cap differs from 250 W, the run is not comparable with this profile.

## KV cache placement: what is known

- **Native evidence in the 2027-01-01 sweep: none.** The Qwen4 `INFO` line, which feeds the
  `/metrics` engine block, has no KV field. The collector asks for `kv`, but nothing comes back.
- **Evidence from the source (static).** With a head dimension of 256, `TINTERO_QWEN4_KV=q8` selects
  Q8. When VMM is supported, elastic mapping is on, so the engine prints
  `Qwen4 KV cache: <mode> (<GiB> mapped for <ctx>/<max> ctx, elastic=vmm)` on stderr at start-up.
  The server sends the engine's stderr to `/dev/null` unless the config sets `log`. The production
  config does not set it, so the line was lost. Q8 is therefore the predicted format, not
  a verified one: the 2027-01-01 results claim neither Q8 nor F16.
- **Tier.** The KV buffers are device allocations. Nothing reported shows whether any of the KV was
  parked in host memory or written to disk during a request. A cache hit (`cache_n`) shows reuse,
  not where the reused state was kept.

## Factor catalogue

A factor is evaluable only when the running backend reports its **effective** state.

| Factor | Tintero setting (engine-read) | Native evidence available | Status |
|---|---|---|---|
| KV in VRAM, F16 baseline | `TINTERO_QWEN4_KV=f16`. This is not the production setting. | the start-up stderr line, if `log` is set. For F16 the line appears only when elastic mapping is on, so without VMM the F16 arm stays `unverified`. | evaluable with a log |
| KV quantisation Q8/Q4 | `TINTERO_QWEN4_KV`, `_KV_Q8`, `_KV_Q4` | same stderr line | evaluable with a log |
| Elastic KV mapping | `TINTERO_QWEN4_ELASTIC`. `_ELASTIC_KV` is read only by `doctor.py`, not by the engine. | `elastic=` in the same line | excluded from the sample (see below) |
| KV parking in host RAM | `TINTERO_QWEN4_SLOT_PARK_MIB`, which takes effect only with `PREFIX=1` and `CACHE_SLOTS > BATCH`. With park 0, cache slots equal the active slots. | `slot_park_mib` and `cache_slots` in `INFO`. With `TINTERO_QWEN4_BATCH_TRACE=1`, stderr also logs `parked_bytes` and `restored_bytes` per event, but it adds a line per decode step. | events logged. The tier comes only from the source: pageable host memory. |
| KV offload to NVMe | `TINTERO_QWEN4_SLOT_DISK_MIB` exists only in Tintero `75685722`, the corpus revision, not the deployed one | none | excluded: a different revision breaks matching |
| Prefix reuse and checkpoints | `TINTERO_QWEN4_PREFIX*` | `cache_n` per request shows reuse, but not the restore point or its tier | partial: reuse only |
| Shared system prefix | `TINTERO_QWEN4_SYSTEM_PREFIX_MIB`, which takes effect only with `PREFIX=1`, no batching, and a system block of at least one prefill chunk (1024 tokens on HIP) | `system_prefix` in `INFO`: the chunk size when enabled, even if no request qualifies | excluded: LongServe system blocks are about 40 tokens |
| PLE caches | `TINTERO_QWEN4_PLE_*` | stderr statistics only, with `TINTERO_QWEN4_PLE_STATS` | unverified |
| Embedding cache | `TINTERO_QWEN4_HOST_EMBD` (embeddings on host instead of device) | none at runtime | unverified |
| Adaptive memory manager | `TINTERO_QWEN4_ADAPT_EVERY`, `_ADAPT_MAX_SWAPS`, `_ADAPT_MIN_FREQ` (expert swapping) | expert residency in `INFO`, `expert_upload_mib` and `expert_disk_mib` per request | partial. It concerns experts, not KV. |
| Expert residency (context) | start-up placement | `experts_vram/ram/disk`, `expert_cache_mib` | native |
| Concurrent sessions, shared prefix | `BATCH`, `CACHE_SLOTS` | `cache_slots`, `active_slots`, queue counters | native for load, not for memory |
| Logit parity | `TINTERO_QWEN4_DUMP_LOGITS` dumps the FP32 logits of the last prompt position to one file, overwritten on every request by every slot. It disables the compact top-20 path for that prompt row only. | partial: first token, serial requests only | usable only in both arms, after an A/A check |

`slot_disk_mib` and `adaptive_rdna4` are keys requested by Benchmancer's collector. They do not
occur in the deployed Tintero source.

## Matched comparison rules

1. **Change one factor.** Both arms share:
   - the weights digest, engine revision and binary digest;
   - tokenizer, template digest, and the rendered `messages_sha256` and `tokens_sha256`;
   - sampling, reserve, context, hardware, driver and power cap;
   - the full engine `env`, except the keys the comparison overrides.

   M10's check removes CLI flags, but Tintero's factors are environment variables, so a future
   validator must compare the complete `env` and `args` with only the factor's keys removed.
   That validator does not exist yet.
2. **Check the effective state.** At the start of each block, read the reported state from the
   instance log and `/metrics`, and compare it with the arm's intended value. A mismatch or a
   missing field marks the comparison `unverified` and skips it. It is never silently relabelled.
3. **Order.** Run ABBA blocks (A1, B1, B2, A2) with one engine start per block and a fixed shuffle
   inside each block.
   - Quality comparisons split instances into S1, which runs in A1 and B1, and S2, which runs in
     B2 and A2. Each instance runs once per arm, and each pair sits in adjacent blocks.
   - Parity comparisons run every instance in all four blocks. A1 against A2, and B1 against B2,
     measure the system's own A/A reproducibility under MTP, batching and chunked prefill.
4. **Unit of analysis.** The unit is the case instance, defined as family × depth × seed, as in
   #31. Results are stratified by family and window, never pooled across windows, and repeats
   are not new samples.
5. **Dedicated instance only.** Production is never reconfigured. Foreign traffic is excluded
   through the queue counters and the server's request totals (`history` must be `ok`).

## Metrics and gates

| Group | Metric | Rule |
|---|---|---|
| Correctness (binary) | strict and semantic pass, abstention, format, truncation | paired McNemar exact on discordant instances, with a paired-difference interval (Newcombe method 10) |
| Correctness (continuous) | field F1 | mean of per-instance paired F1 differences (B − A), with a percentile bootstrap 95 % CI resampling instances (10,000 resamples, fixed seed); no threshold is applied |
| Equivalence | identical output text per instance | lossless factors: B/A agreement compared with the A/A agreement |
| Logit parity | max abs and KL of the dumped logits | only when both arms enable the dump and A/A shows it changes no tokens; otherwise `not_available` |
| Latency | TTFT, prefill tok/s, server decode tok/s, aggregate decode | paired median difference with a bootstrap CI over instances; the block-to-block difference is reported too |
| Memory | VRAM and GTT peak, server RSS and swap, host `MemAvailable` minimum | sampler peaks per block; a tier claim needs a native field |
| Energy | GPU J, Wh per valid request and per correct answer | only with sampler coverage `ok` and the LS-01 audit method ([#34](https://github.com/choruzo/Benchmancer/pull/34)); the configured cap is stated |
| Sessions | cross-session canaries, history `ok` | any leak fails the comparison |
| Cancellation | prefill and decode cancel, then an immediate identical request | the follow-up must equal the uncancelled run of the same arm |
| Concurrency | per-session pass, Jain fairness, start skew | reported per load level |

**Parity gate.** Lossless factors (prefix reuse, parking, system prefix) pass when B/A output
agreement is not below A/A agreement. A failure does not stop the subset: it is finished, and the
failure rate is published with a Clopper-Pearson interval before the gate is applied. An A/A failure
voids the B comparison. Lossy factors (KV Q8/Q4) have no parity gate. Their quality difference is
reported with its interval, and it is never called "no effect" when that interval is wide.

**Multiplicity.** The confirmatory tests are the parity gates of `prefix-off-on` and of `park-0-on`,
the latter once it is unblocked. They use Holm correction across the two. Everything else is
exploratory, including the KV quality comparison, which has about 60 paired instances per window. Certification needs at least 30 distinct seeds per cell and the
Wilson gate documented in LongServe.

## Sample plan and cost

The [sample](../examples/ls04/memory-plan.sample.json) holds three comparisons. It assumes an instance
log for the engine's start-up and trace lines.

| Comparison | Preconditions | Instances | Waves | Requests | Hours |
|---|---|---:|---:|---:|---:|
| KV f16 → q8_0: `lookup`/`multi4`/`revision` at depths 25 and 75, windows 32K and 128K | instance `log`; VMM for the F16 line | 120 | 240 | 240 | 1.57 |
| Prefix reuse off → on: `agents`/`handoff`, 2 turns, windows 32K and 128K | — | 40 | 160 | 320 | 1.63 |
| Slot park 0 → 8 GiB: `agents`, 8 sessions × 2 turns, 32K | `PREFIX=1`, 8 cache slots, `BATCH=4`, `BATCH_TRACE=1` in both arms; **blocked on the 2027-01-01 host's RAM headroom** | 10 | 40 | 640 | 1.52 |
| **Total** (12 engine starts) | | 170 | 440 | 1,200 | 5.13 (7.70 with 50 % margin) |

**Assumptions.** These are recorded in the sample, and the tests recompute the table from them.
- **TTFT:** the 2027-01-01 sweep medians, 7.4 s at 32K and 31.1 s at 128K, measured with one
  cold session. For concurrent sessions, prefill is charged once per session. This is a ceiling
  for compute-bound prefill, but it has not been measured beyond one session.
- **Decode:** 2.4 s per session, which is a ceiling (the full 512-token reserve at about 217
  tok/s). Answers in the sweep took 0.07–0.3 s after TTFT.
- **Later turns:** 2 s per session when cached. They pay the full prefill in the prefix-off arm,
  and in the park-off arm, where 8 sessions share 4 cache slots.
- **Margin:** 2 s per wave.
- **Engine start:** 120 s, which has not been measured.
- **Latency:** `park-0-on` reports none, because its trace adds a stderr line per decode step.

**Excluded from the sample, with reasons:**
- *Shared system prefix:* LongServe system blocks are shorter than one prefill chunk, so the
  comparison would pass parity while measuring nothing. It needs a case family with a long
  system block, which would change the `long*.py` digests.
- *NVMe offload:* the setting exists only in another revision.
- *Forced elastic off:* it changes allocation for every factor and needs its own design.
- *PLE, embedding cache and the adaptive manager:* there is no native runtime report.
- *Checkpoint restore:* only covered indirectly, by prefix reuse.
- *Cancellation:* runs as a sub-check inside each comparison, not as a factor.

## Prerequisites for a physical window

Each of these needs explicit operator approval for a specific window:

- **Instance.** A dedicated Tintero instance, separate from the production Qwen4 service, with its
  own port, its own slots, and `log` set so the engine's start-up lines are kept.
- **Evidence.** Native or logged evidence exists for every factor to be run. Until it does, only
  the claims that the available evidence supports are made.
- **Headroom.** Before the window: VRAM free of at least 1 GiB after load, `MemAvailable` above the
  parking budget plus 4 GiB, and server swap at 0. The parking budget must be sized from the
  logged per-slot size at 32K, since 4 slots are parked. With the 2027-01-01 host, which had
  10.1–10.5 GiB available and swap exhausted, the parking comparison is blocked. Swap, limits, the power cap and thermal
  protections are not changed to make room.
- **Approval package.** The frozen plan digests, the expected request count and duration, the
  disk space (about 0.05–0.1 MB per wave plus 12.5 MB of corpus), the review status and the stop
  criteria.
- **Stop criteria.** The sample lists them in full:
  - a safety incident or thermal pause;
  - server swap activity;
  - VRAM headroom under 1 GiB;
  - a cap other than 250 W at the start of any block;
  - foreign traffic;
  - `cache_n > 0` on a cold comparison;
  - two consecutive invalid waves;
  - an effective state that is missing or mismatched.

## Acceptance criteria for this design

These are for the operator and reviewers to tick.

- [ ] Every factor's status is grounded in evidence the backend reports or logs today, with
  predictions from the source labelled as such.
- [ ] The matching, ordering and unit-of-analysis rules are adequate, and the future validator
  compares the full `env`.
- [ ] Parity gates are calibrated against A/A, they are separate from quality comparisons, and
  energy is gated by validation.
- [ ] The cost, prerequisites and stop criteria are acceptable. No run is authorised.
- [ ] The observability fields are agreed with Tintero. This is a separate proposal, not a change.
