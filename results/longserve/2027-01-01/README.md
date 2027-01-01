# LongServe exploratory sweep on the R9700 · 1 January 2027

[Protocol](../../../docs/longserve.md) · [Manifest](manifest.json) · [Audit record](audit.json) · [Per-wave rows](waves.jsonl) · [Analysis](analysis.md)

This is an exploratory retrieval sweep, not a certification. No cell meets the LongServe certification gate, which needs at least 30 distinct seeds per cell and a Wilson lower bound of at least 80 %. The collector marked all 25 lookup depth × window cells `sufficient: false`. The `absent` and `multi4` cells have no certification gate in the collector.

## Setup

| Item | Value | Source |
|---|---|---|
| Evaluated model | `qwen4`, engine `qwen4-native`, server 0.4.1, 260,096-token context, 4 slots, MTP on, all 10,496 experts in VRAM | run manifest |
| Weights | `Qwen4-35B-A3B · IQ3_XXS`, 2-part GGUF, quantization from the file name. The full weights identifier is kept in the private run artifacts only. Digest not recorded. | operator capture of the service configuration |
| Engine | Tintero, HIP backend, KV setting `q8`, PLE VRAM cache 512 MiB, MTP 3 steps, prefix reuse on, batch 4 | operator capture |
| Decoding | temperature 0, top_p 1, reasoning effort `none`, thinking budget 0 | manifest and capture |
| GPU | AMD Radeon AI PRO R9700, 31.9 GiB VRAM, PCIe 32 GT/s x16. **Power cap configured at 250 W**, read from `power1_cap` when the sampler started. | manifest |
| Benchmancer | 0.2.0 wheel, Python 3.14.4, `longserve-1` protocol | environment record |
| Plan | 125 waves, one cold session each, English, reserve 512 tokens, windows 8K–128K | plan, `plan_sha256` in the manifest |

The profile label `iq3xxs-ngramq8-kvf16-mtp3` was typed by the operator. The verifier checks it as a string and does not derive it from the server. Its `kvf16` part disagrees with the captured KV setting `q8`, and the run manifest has no native field for the KV format or its memory tier. **Q8 is the format predicted** from the captured configuration and a read-only check of the deployed Tintero source (`01594f53`, head dimension 256). It was **not verified during the original run**: the engine's start-up KV line went to `/dev/null`, because the service config sets no `log`. These results therefore do not claim that either Q8 or F16 was used. See the [LS-04 design](https://github.com/choruzo/Benchmancer/pull/36).

## Verification

- The original receipt was regenerated from the unchanged run files, corpus, plan and collector modules with `benchmancer.verify_longserve`. It matched byte for byte: 125 planned, 125 submitted, 125 valid groups, 69 passed, every request `ok`.
- The original run directory and receipt were not modified. This directory holds derived data only. [sweep_audit.py](../../../benchmancer/sweep_audit.py) produced `waves.jsonl` and `audit.json` from the private files. `audit.json` records the tool's digest and a copy of the receipt, which contains only hashes and counts.
- [analysis.md](analysis.md) is rebuilt from the two public files alone, and a test checks it:

```bash
python3 -m benchmancer.sweep_audit analyze results/longserve/2027-01-01
```

- **Limit of the independent check.** The public rows carry no prompts, answers, corpus or telemetry. Grades, the failure taxonomy and the energy figures cannot be regraded from this directory. They can be recomputed from the private run with `sweep_audit audit`. The taxonomy is also cross-checked there: each label must agree with the recorded strict and semantic grade.

## Retrieval

| Family | Exact | Semantic | Distinct instances |
|---|---:|---:|---:|
| `lookup` | 56/75 | 56/75 | 15 (3 seeds × 5 depths) |
| `absent` | 0/25 | 1/25 | 5 (seed 201) |
| `multi4` | 13/25 | 24/25 | 5 (seed 301) |

A wave's facts depend on family, depth and seed, not on the window. Each instance is rendered at all five windows, so the windows are repeated measurements of the same instance. The `absent` and `multi4` results each rest on a single seed.

- **Lookup by depth.** Each depth × window cell holds three seeds. Answers were always correct at depths 5 % and 25 % (30/30), against 11/15 at 50 %, 6/15 at 75 % and 9/15 at 95 %. Per-window totals range from 10/15 to 13/15 and show no trend with length.
- **Which value was returned.** All 19 failed lookups returned the key of the asked ticket's `staging` record. In these cases that record sits at 8 % of the context, before the production record. None returned the `-B` near-match or a value that is absent from the context. The depth effect is therefore confounded with the position of this competing record. This run does not separate the two. [#31](https://github.com/choruzo/Benchmancer/issues/31) designs that comparison.
- **Absent.** At 5 % and 25 % the model returned the key of the `-archive` record, which is placed at the target depth (10 waves). At 50–95 % it returned the same-ticket `staging` key at 8 % (14 waves). One wave abstained with `UNKNOWN`, wrapped in a Markdown code fence. The strict grade counts it as a failure and the semantic grade as a pass. Every `absent` context contains near-identical identifiers, so the 0/25 does not measure abstention without them.
- **Multi4.** Of the 12 strict failures, 11 are complete, correct answers inside a Markdown code fence, which is a format failure. The last one returned all four correct values without their `V` prefix.
- **Earlier reports corrected.** An earlier informal summary said every `absent` answer returned the `-archive` key. A first draft of this audit said one `multi4` answer held a value absent from the context. The recorded evidence above supersedes both.

## Performance

Median TTFT was 1.8 s at 8K, 7.4 s at 32K and 31.1 s at 128K. Prefill ran at 4,204–4,383 tokens/s and server-reported decode at 197–218 tokens/s. The full table is in the analysis.

## GPU energy

- **Sensor.** The values are estimates of GPU energy from the card's native telemetry: `power1_average` on the R9700, read every 0.1 s in microwatts. They are not externally calibrated electrical measurements. The 15,100 samples are all whole watts, with a median step of 100 ms and a maximum of 110 ms. The sensor's internal averaging window is not recorded.
- **Three quantities.** *Total GPU energy* integrates the sensor over each request interval, idle draw included. *Incremental energy* subtracts an idle reference. The only idle periods are the padding before the sweep (10 W, 43 samples) and after it (18 W, 41 samples). The gaps between waves last 13–184 ms, so incremental energy is given as a range for both references. *Whole-server consumption* was not measured and is not reported.
- **Independent check.** `sweep_audit` integrates the raw samples again with its own code and does not call the collector's function. The method is the same, though: trapezoids over the request interval, with edge power linearly interpolated, and the same coverage rules. The two implementations agree on all 125 waves, with a maximum relative difference of 7e-16. That validates the arithmetic, not the method. Holding each sample until the next one instead changes the total by −0.11 %. An averaging sensor can spread energy across neighbouring waves that are 44 ms apart, so the totals are robust, but per-wave figures for short 8K waves are the least robust. Synthetic regression tests cover constant power over waves of unequal duration in both integrators, exact edges, gaps, and a synthetic run through the whole audit.
- **The ~1,820 J anomaly.** An earlier informal report said waves of very different duration had similar energy, around 1,820 J. The data are consistent with a record-selection error in the manual inspection, which the operator accepted; no collector defect was found. The 32K waves lie between 1,820 and 1,894 J, and energy scales with duration, from about 450 J per 8K wave to about 7,700 J per 128K wave. The per-window table in the analysis lists the per-wave range.
- **Results.** The total is 367 kJ (101.9 Wh) over 125 valid requests. Incremental energy is 94.5–97.8 Wh. That is 0.815 Wh per valid request and 58.5 J per 1,000 input tokens. Per exact correct answer it is 1.477 Wh, and per semantically correct answer 1.258 Wh, with the energy of failed attempts included in both. Per-window and per-family figures, including mean power, are in the analysis. Energy per exact correct answer is not computed for `absent`, which has none.
- **Samples above the cap.** 33.3 % of the samples exceed the configured 250 W. The peak is 327 W, and the longest run above the cap is 6 consecutive samples, about 0.5–0.7 s. The recording does not establish a cause, and none is claimed.

## Qualifications

- **Exploratory.** There are three seeds per lookup cell and one seed each for `absent` and `multi4`. There is no statistical certification.
- **Shared instance.** The sweep ran against the production Qwen4 service, not a dedicated instance. The runner's queue samples saw at most one request in flight during waves, none in the 30 samples that fall in the gaps between waves, and none before or after the sweep. Sampling at 4 Hz can miss short requests, so this does not establish exclusive use.
- **Memory.** Swap was effectively exhausted throughout: 0–1.3 MiB free. Available RAM never fell below 10.1 GiB, and peak VRAM use was 28.4 of 31.9 GiB. The server process had no swapped pages in its samples. No limits were changed.
- **Not established.** The run does not establish KV cache placement, PCIe traffic, or per-session and whole-system energy.
