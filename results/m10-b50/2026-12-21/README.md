# M10 functional validation on the Intel Arc Pro B50 · 21 December 2026

[Protocol](../../../docs/configs.md) · [Manifest](manifest.json) · [Run index](index.json) · [Analysis](analysis.md)

This run validates the configuration matrix protocol on the secondary GPU. It holds one real same-model matched comparison. It is not a performance benchmark and does not compare with the R9700 results. The R9700 was reserved for external inference optimisation work and was not used.

## Setup

| Item | Value |
|---|---|
| Model | gemma-4-E4B-it-qat, `UD-Q4_K_XL`, SHA-256 `df0fd4ee…a4de3` |
| Engine | llama.cpp `451b89bae`, Vulkan (Mesa ANV) restricted to the Intel ICD |
| Hardware | Intel Arc Pro B50 16 GB (PCI 07:00.0), 70 W limit, `xe` driver, Linux 7.0.0-48, mesa-vulkan-drivers 26.2.4 |
| Server | `-c 32768 -np 1 -t 4 -fa on`, transient user unit with `nice` and a CPU quota, loopback only |
| Suite | [contracts v1](../../../docs/contracts.md), modes `prompt` and `tool`, 22 fixtures, `max_tokens 2048`, `temperature 0` |
| Design | 3 configurations, 2 repeats, ABBA blocks, seed 2027, 6 blocks, 264 attempts |

Configurations:

- `base`: reasoning on, KV f16.
- `no-reasoning`: `-rea off`.
- `kv-q8`: KV cache `q8_0`.

Each matched comparison changes only one factor. The validator checks this, including the launch command with the factor's own flags removed.

## Results

| Comparison | Pairs | Both pass | Only A | Only B | Both fail | Difference B − A [95 % CI] | Discordant cases A/B | McNemar p (cases) |
|---|---:|---:|---:|---:|---:|---|---:|---:|
| reasoning on → off | 88 | 78 | 6 | 2 | 2 | −5 % [−14 %, +5 %] | 3/1 | 0.625 |
| KV f16 → q8_0 | 88 | 84 | 0 | 0 | 4 | 0 % [0 %, 0 %] | 0/0 | 1.000 |

- **Reasoning off.** It lost three cases. `c02-pedido` in `prompt` and in `tool` got the order total wrong, and `c03-servicio` in `prompt` returned invalid JSON. It gained one: `c20-programar` in `prompt`, where reasoning had produced `canario.activo=true`. With 4 discordant cases, the test has very little power, so no effect of reasoning on this suite can be claimed.
- **KV cache.** q8_0 left the outcome of all 44 cases unchanged.
- **Cost.** Reasoning-off blocks took 62–65 s, against 365–453 s for the reasoning blocks. That wall time belongs to this host and this functional run, not to a performance measurement.
- **Repeats.** At temperature 0, both repeats gave identical outcomes in every configuration. The exact test therefore runs on cases, with the majority of each case's repeats, not on the 88 pairs.
- **Incidents.** There were no infrastructure incidents or thermal pauses. The highest recorded GPU temperature was 72 °C.

## Reproduce the analysis

```bash
python3 -m benchmancer.configs analyze results/m10-b50/2026-12-21/manifest.json results/m10-b50/2026-12-21/index.json
```

The output must match [analysis.md](analysis.md), and a test checks it. The attempt files hold only the public fields of each row (`contracts.public`), without model output. [m10-b50-driver.py](../../../examples/m10-b50-driver.py) executed the plan.
