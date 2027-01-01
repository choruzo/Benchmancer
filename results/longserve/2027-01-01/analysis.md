## Counts

Planned 125 · submitted 125 · valid 125 · passed 69

A wave's facts depend on family, depth and seed, not on the window. The same instance is
rendered at every window, so windows are repeated measurements of one instance, not new samples.

| Family | Distinct instances | Seeds | Valid | Exact | Semantic | Mean field F1 | Fenced JSON | Truncated |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `lookup` | 15 | 3 | 75 | 56/75 | 56/75 | 0.747 | 0 | 0 |
| `absent` | 5 | 1 | 25 | 0/25 | 1/25 | 0.040 | 1 | 0 |
| `multi4` | 5 | 1 | 25 | 13/25 | 24/25 | 0.960 | 11 | 0 |

## Lookup by depth and window

Each cell holds three distinct seeds. A depth row repeats its three instances at every window,
so its 15 observations are not independent and no interval is given for it. Each window column
holds 15 distinct instances; its Wilson 95 % interval is in the last row.

| Depth | 8K | 16K | 32K | 64K | 128K | Total |
|---|---:|---:|---:|---:|---:|---:|
| 5 % | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 15/15 |
| 25 % | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 15/15 |
| 50 % | 3/3 | 2/3 | 1/3 | 2/3 | 3/3 | 11/15 |
| 75 % | 2/3 | 1/3 | 2/3 | 0/3 | 1/3 | 6/15 |
| 95 % | 2/3 | 2/3 | 1/3 | 2/3 | 2/3 | 9/15 |
| Total | 13/15 | 11/15 | 10/15 | 10/15 | 12/15 | 56/75 |
| Wilson 95 % | [62.1 %, 96.3 %] | [48.0 %, 89.2 %] | [41.7 %, 84.9 %] | [41.7 %, 84.9 %] | [54.8 %, 93.0 %] | |

## Outcomes from recorded evidence

Each answer is compared with the records placed in its own context. A fenced answer is classified
by its content; the exact grade still counts it as a failure. No answer text is published.

| Family | `abstained` | `correct` | `near_match_suffix_archive` | `prefix_dropped` | `same_ticket_wrong_environment` |
|---|---:|---:|---:|---:|---:|
| `lookup` | 0 | 56 | 0 | 0 | 19 |
| `absent` | 1 | 0 | 10 | 0 | 14 |
| `multi4` | 0 | 24 | 0 | 1 | 0 |

### Wrong values by target depth

For single-key answers whose value was not the expected one: the target depth of the record
that holds the returned value.

| Family | Target depth | Waves | Outcome | Depth of the returned record |
|---|---:|---:|---|---|
| `lookup` | 50 % | 4 | `same_ticket_wrong_environment` | 8 % ×4 |
| `lookup` | 75 % | 9 | `same_ticket_wrong_environment` | 8 % ×9 |
| `lookup` | 95 % | 6 | `same_ticket_wrong_environment` | 8 % ×6 |
| `absent` | 5 % | 5 | `near_match_suffix_archive` | 5 % ×5 |
| `absent` | 25 % | 5 | `near_match_suffix_archive` | 25 % ×5 |
| `absent` | 50 % | 4 | `same_ticket_wrong_environment` | 8 % ×4 |
| `absent` | 75 % | 5 | `same_ticket_wrong_environment` | 8 % ×5 |
| `absent` | 95 % | 5 | `same_ticket_wrong_environment` | 8 % ×5 |

## Latency and throughput (medians)

| Window | Waves | Prompt tokens | TTFT s | Prefill tok/s | Server decode tok/s |
|---|---:|---:|---:|---:|---:|
| 8K | 25 | 7664 | 1.79 | 4359 | 218 |
| 16K | 25 | 15840 | 3.65 | 4383 | 217 |
| 32K | 25 | 32194 | 7.40 | 4373 | 213 |
| 64K | 25 | 64899 | 15.03 | 4336 | 208 |
| 128K | 25 | 130310 | 31.08 | 4204 | 197 |

## GPU energy estimate

Sensor `power1_average` on device `0x7551`, read every 0.1 s in microwatts (15100 samples, median step 100.0 ms, maximum 110.0 ms). Configured power cap 250 W, read from `power1_cap`. These are estimates from the GPU's own telemetry, not externally calibrated electrical measurements. The sensor's internal averaging window is not recorded. Whole-server consumption was not measured.

A second implementation of the same method (trapezoids, edges interpolated) agrees with the collector on 125 waves; maximum relative difference 7.3e-16. This checks the arithmetic, not the method. Holding each sample until the next one instead changes the total by -0.11 %. Waves follow each other after 13–184 ms (median 44 ms), so an averaging sensor spreads energy across neighbouring waves; per-wave figures for short waves are the least robust.

Idle references: 10.0 W before the sweep (43 samples) and 18.0 W after it (41 samples); samples more than 1 s before the first or after the last request. There is no idle period between waves. Incremental energy is given for both references.

| Quantity | Value |
|---|---:|
| Total GPU energy over request intervals | 366963 J · 101.934 Wh |
| Incremental over the idle references | 340104–352041 J · 94.473–97.789 Wh |
| Per valid request (125) | 0.815 Wh |
| Per exact correct answer (69), failed attempts included | 1.477 Wh |
| Per semantic correct answer (81), failed attempts included | 1.258 Wh |
| Per 1,000 input tokens | 58.50 J |
| Whole-server energy | not measured |

### By window

| Window | Waves | Energy J | Per wave J (min–max) | Mean power W | J / 1,000 input tokens | Exact | Semantic | Wh / exact | Wh / semantic |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 8K | 25 | 11226 | 428–502 | 234.1 | 58.59 | 15/25 | 19/25 | 0.208 | 0.164 |
| 16K | 25 | 22776 | 886–962 | 240.2 | 57.51 | 14/25 | 16/25 | 0.452 | 0.395 |
| 32K | 25 | 45973 | 1820–1894 | 244.4 | 57.12 | 11/25 | 15/25 | 1.161 | 0.851 |
| 64K | 25 | 93608 | 3708–3808 | 246.4 | 57.70 | 12/25 | 14/25 | 2.167 | 1.857 |
| 128K | 25 | 193380 | 7618–7821 | 247.5 | 59.36 | 17/25 | 17/25 | 3.160 | 3.160 |

### By family

| Family | Waves | Energy J | Wh | Wh / valid request | Exact | Semantic | Wh / exact | Wh / semantic |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `lookup` | 75 | 219299 | 60.916 | 0.812 | 56/75 | 56/75 | 1.088 | 1.088 |
| `absent` | 25 | 73271 | 20.353 | 0.814 | 0/25 | 1/25 | not computed: no correct answers | 20.353 |
| `multi4` | 25 | 74393 | 20.665 | 0.827 | 13/25 | 24/25 | 1.590 | 0.861 |

### Samples above the configured cap

5028 of 15100 samples (33.3 %) exceed 250 W; peak 327 W. The longest run of consecutive samples above the cap is 6 samples, 0.5–0.7 s; above cap + 10 W, 2 samples, 0.1–0.3 s. The recording does not establish a cause.

## Host and isolation

- Swap free during the run: 0.0–1.3 MiB; server process swap at most 0 bytes. Minimum available RAM 10.1 GiB. Peak VRAM used 28.4 of 31.9 GiB.
- Server queue samples: at most 1 request in flight during waves, 0 in the gaps between waves (30 samples) and 0 before or after the sweep (42 samples). Sampling at 4 Hz can miss short requests, so this does not establish exclusive use.
