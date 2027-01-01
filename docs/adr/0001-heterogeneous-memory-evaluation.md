# ADR 0001 · Matched evaluation of heterogeneous-memory configurations

- Status: proposed (design only, [#33](https://github.com/choruzo/Benchmancer/issues/33))
- Date: 2027-01-01
- Related: [LongServe](../longserve.md), [configuration matrix (M10)](../configs.md), [#30](https://github.com/choruzo/Benchmancer/issues/30), [#31](https://github.com/choruzo/Benchmancer/issues/31)
- Protocol: [longserve-memory.md](../longserve-memory.md) · Observability proposal: [tintero-memory-observability.md](../proposals/tintero-memory-observability.md)

## Context

Tintero exposes several memory optimisations: KV quantisation, elastic KV mapping, parking idle
slots in host memory, prefix reuse with checkpoints, a shared system prefix, PLE caches, and
expert residency across VRAM, RAM and disk. Benchmancer should measure what each one changes in
quality, latency, memory and energy. It should not credit an effect to a storage tier without
evidence from the backend that the data lived there.

The 2027-01-01 sweep shows the gap. The service configuration set the KV mode to `q8`, while the
operator's profile label said `kvf16`. The server's `/metrics` engine block reports expert
residency, slots, parking, MTP and context, but no KV mode, KV tier, elastic mapping or PLE
state. The collector already asks for `kv`, `slot_disk_mib` and `adaptive_rdna4`; Qwen4 returns
none of them. The engine prints its KV mode only on its own stderr at start-up. It does so only
when the mode is not F16 or elastic mapping is on, and the service journal does not carry that
stream. The engine also keeps F16 regardless of the setting when the attention head dimension is
not a multiple of 32. The KV format used in the sweep is therefore unknown.

## Decision

1. **One factor per matched comparison.** The two arms share the weights digest, tokenizer,
   chat template, rendered input digests, sampling, reserve, context limit, slot count, hardware
   and driver, and the 250 W configured power cap of the current R9700 profile. The validator
   rejects any other difference, including in the launch command once the factor's own settings
   are removed. This reuses the M10 rule.
2. **Native evidence gates every tier or mode claim.** A factor is *evaluable* only when the
   backend reports its effective state for the running process: the reported value, not the
   requested setting. Without that report the arm is recorded as `unverified`. Quality and
   latency may still be published, but never attributed to the factor. A cache hit (`cache_n`)
   shows reuse, not where the reused state was stored.
3. **Separate parity gates from quality comparisons.** Changes that are lossless by construction
   (prefix reuse, checkpoints and restore, slot parking, elastic mapping) must meet an exact gate:
   the same tokens, and the same logits where native traces exist. Lossy changes (KV Q8/Q4) are
   compared on quality with paired statistics, and they do not need parity.
4. **Energy only when validated.** Energy is reported only when the sampler's coverage checks
   pass and the [#30 audit](../../results/longserve/2027-01-01/README.md) method applies. It is
   GPU telemetry, labelled with the configured cap.
5. **Design only.** This ADR changes neither Tintero nor any service, and it runs no inference.
   Each physical window needs separate operator approval. A dedicated instance is a
   precondition. The production service is never reconfigured for an experiment.

## Consequences

- Most factors cannot be evaluated today. The current Qwen4 build reports only expert residency,
  slot count, parking budget and cache hits natively. The observability proposal lists the
  minimum fields needed. It is a separate document with no implementation.
- Runs recorded before the backend reports these fields stay valid for what they measured. They
  cannot support claims about KV format or tier.
- Every restart of a configuration costs time. The plans use ABBA blocks, in which each
  configuration is started once per block, instead of interleaving single requests.

## Alternatives rejected

- **Infer the tier from latency or VRAM deltas.** Confounded by allocator pooling, expert
  uploads and other processes sharing the card.
- **Trust the launch settings.** The sweep shows that settings and labels disagree, and that the
  engine can silently fall back to F16.
- **One combined "optimised" arm against the baseline.** No effect could be attributed to a
  single factor.
