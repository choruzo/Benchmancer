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
residency, slots, parking, MTP and context. It reports no KV mode, KV tier or PLE state. The
collector asks for `kv`, but Qwen4 never reports it.

The engine prints its effective KV mode, the mapped size and the elastic state on stderr at
start-up. With this model's head dimension of 256 and elastic mapping on, which needs VMM support
plus either `BATCH>1` or a KV larger than 128 MiB, that line is printed, and the source
predicts Q8. The server, however, sends the engine's stderr to `/dev/null` unless its
config sets `log`, and the production config does not set it. The KV format used in the sweep is
therefore predicted by the source but not recorded.

## Decision

1. **One factor per matched comparison.** The two arms share the weights digest, tokenizer,
   chat template, rendered input digests, sampling, reserve, context limit, slot count, hardware
   and driver, the full engine environment, and the 250 W configured power cap of the current R9700
   profile. Tintero's factors are environment variables, so the M10 launch-command check is not
   enough. A future validator must compare the complete `env` and `args` with only the factor's
   own keys removed. That validator does not exist yet.
2. **Native evidence gates every tier or mode claim.** A factor is *evaluable* only when the
   backend reports its effective state for the running process: the reported value, not the
   requested setting. An engine start-up line kept through the instance log counts as native
   evidence. Without such a report the arm is recorded as `unverified`. Quality and
   latency may still be published, but never attributed to the factor. A cache hit (`cache_n`)
   shows reuse, not where the reused state was stored.
3. **Separate parity gates from quality comparisons.** Changes that are lossless by construction
   (prefix reuse, checkpoints and restore, slot parking) must agree with arm A at
   least as often as arm A agrees with itself. That A/A baseline is measured in the same ABBA
   blocks, because MTP, batching and chunked prefill can make a single arm irreproducible. Logits
   are compared only where both arms produce the same native dump. Lossy changes (KV Q8/Q4) are
   compared on quality with paired statistics, and they do not need parity.
4. **Energy only when validated.** Energy is reported only when the sampler's coverage checks
   pass and the LS-01 audit method ([#34](https://github.com/choruzo/Benchmancer/pull/34)) applies. It is
   GPU telemetry, labelled with the configured cap.
5. **Design only.** This ADR changes neither Tintero nor any service, and it runs no inference.
   Each physical window needs separate operator approval. A dedicated instance is a
   precondition. The production service is never reconfigured for an experiment.

## Consequences

- Few factors can be evaluated today. The current Qwen4 build reports expert residency, slot
  count, parking budget and cache hits natively. Setting `log` on a dedicated instance adds the
  KV mode without any code change. The observability proposal lists the
  minimum fields needed. It is a separate document with no implementation.
- Runs recorded before the backend reports these fields stay valid for what they measured. They
  cannot support claims about KV format or tier.
- Every restart of a configuration costs time. The plans use ABBA blocks, in which each
  configuration is started once per block, instead of interleaving single requests.

## Alternatives rejected

- **Infer the tier from latency or VRAM deltas.** Confounded by allocator pooling, expert
  uploads and other processes sharing the card.
- **Trust the launch settings.** The sweep shows that settings and labels disagree. The engine
  can also fall back to F16 for models whose head dimension is not a multiple of 32, even though
  that does not apply to this model.
- **One combined "optimised" arm against the baseline.** No effect could be attributed to a
  single factor.
