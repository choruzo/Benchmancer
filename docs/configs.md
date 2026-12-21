# Controlled configuration matrix (configs v1)

[Methodology](methodology.md) · [Source](../benchmancer/configs.py) · [R9700 matrix, prepared](../examples/m10-r9700-matrix.json) · [B50 validation matrix](../examples/m10-b50-matrix.json)

Model quality depends on more than the weights. Quantization, KV cache format, speculative decoding, reasoning budget, engine revision, hardware and thermal behaviour all move scores. This protocol makes a comparison defensible by declaring what varies, proving that everything else is equal, running counterbalanced repeats and reporting paired outcomes with their uncertainty.

## Manifest

A manifest is a versioned JSON file (`version: 1`). It contains:

- `factors`: the levels of each factor under study, for example `quantization`, `kv_cache`, `mtp`, `reasoning` and `effort`.
- `configurations`: one per runnable setup, with its factor levels and full `metadata`. A configuration can be `status: blocked` when its weights or hardware are unavailable. It then stays in the manifest and is never scheduled.
- `comparisons`: pairs of configurations and the factors they vary (`vary`), declared before any run. A comparison that uses a blocked configuration must be blocked too.
- `design`: the number of repeats, the block order (`abba` or `shuffled`) and a seed.
- `thermal`: the pause policy and sensor. Pauses are recorded, never used to exclude outcomes.

Every configuration must state this metadata:

| Group | Fields |
|---|---|
| `model` | `name`, `weights_sha256`, `quantization`, `kv_cache` |
| `engine` | `name`, `revision`, `backend` (plus the observed `command`) |
| `decoding` | `draft` (MTP or draft model), `reasoning`, `temperature`, `max_tokens`, optional `draft_tokens` and `draft_weights_sha256` |
| `context` | `declared` (plus the observed `actual`) |
| `hardware` | `accelerator`, `driver`, `power_limit_w` (plus the observed `host` and `thermal`) |
| `budget` | `mode`: `controlled` or `wall_clock`, with `limits` |
| `suite` | `name`, `version`, `digest` of the suite's fixed fixtures, checked against the installed suite |

`python3 -m benchmancer.configs collect --url …` reads what a llama.cpp-compatible server can report, such as the actual context, model path and build. The operator fills in the rest. A value written as `"pending: <how to obtain it>"` marks a field that must be measured on the target machine. `validate` reports every pending value in the runnable configurations. A blocked configuration is never run, so its placeholders are not pending work and its comparisons are not checked. `validate --allow-pending` and `plan --allow-pending` accept a prepared manifest. Analysis never accepts one.

## Matched and native comparisons

`python3 -m benchmancer.configs validate` rejects any comparison group that is not what it claims:

- **matched**: the pair differs exactly in the declared `vary` factors. The metadata may differ only in the paths those factors control. Quantization may change the weights and their hash. MTP may change the draft settings and draft weights. Reasoning or effort may change `decoding.reasoning`. KV cache may change `model.kv_cache`. Every other field must be known (not `unknown`) and identical on both sides. That includes the engine revision, backend, driver, declared and actual context, budget and suite digest. The launch command (`engine.command`) must also be identical once the flags of the varied factor are removed (`-ctk` and `-ctv` for KV cache, `-rea` for reasoning, `-m` for quantization, and the draft flags for MTP). So a hidden change such as another `-c` cannot pass. Every configuration must give a level for every declared factor, and that level must agree with its metadata (`decoding.reasoning`, `model.kv_cache`, `model.quantization`, and whether `decoding.draft` is off). A comparison needs at least one pair of two distinct configurations. Historical runs never qualify.
- **native**: each configuration runs at its own defaults, for example two models with their recommended settings. The report describes these differences and never attributes them to a factor.

All configurations in one comparison share a budget mode. A comparison never mixes `wall_clock` with `controlled`. Tests cover these rejections: a different engine revision, an unknown driver, mixed budget modes, a pair that changes an undeclared factor, weights that change under a KV-cache comparison and historical runs.

## Design and execution

`plan` produces the block schedule and its digest. A block is one configuration running the whole suite once. Switching quantization or MTP needs a server restart, so repeats are interleaved at block level. With `abba`, the order reverses on every repeat and rotates every two repeats. With `shuffled`, it is a seeded permutation. While executing, the operator writes a run index with the plan digest, the suite and one entry per block. Each entry holds the configuration, repeat, output file, incidents (`thermal_pause` with seconds, `infrastructure`, and so on) and, optionally, `temperature_c` readings. [m10-b50-driver.py](../examples/m10-b50-driver.py) is a complete example for a llama.cpp server. A block whose server does not start, or whose run stops on repeated infrastructure errors, goes to `failed` with its incident. The next invocation retries it into a new file. Isolated infrastructure rows inside a completed block are recorded as an incident and stay unscored. The B50 example records the GPU temperature before and after each block and has no pause policy.

Use separate manifests and sections for the two budget modes:

- **Controlled budget** (`controlled`): fixed `max_tokens`, request and action limits per attempt, and no wall-clock limit on the model. It compares capability. The opt-in suites (contracts, recovery, long context) belong here.
- **Fixed wall clock** (`wall_clock`): the original 50-task benchmark with 360 s per task. It measures practical usefulness end to end. Speed, thermal throttling and MTP acceptance count.

## Analysis

`analyze manifest.json index.json` refuses to run in several cases:

- the manifest has problems or pending values;
- the index was produced from another plan, has duplicate or unplanned blocks, or is for another suite;
- a row of a suite that records its digest lacks it or carries a different one;
- a row of the original matrix ran at an effort different from its configuration;
- an outcome is duplicated.

For each pair it reports these values over (case, repeat) pairs scored in both configurations:

- the counts of both passing, only A, only B and both failing;
- the pass rates and their difference;
- a 95 % cluster-bootstrap interval that resamples cases, so repeats of one case stay together and are not counted as independent;
- the exact two-sided McNemar p-value on discordant cases. Each case is decided by the majority of its repeats, so repeats are never counted as independent evidence;
- the number of pairs left unscored, for example unsupported features or infrastructure errors.

With fewer than six discordant cases, it warns that the test has very little power. Incidents, thermal pauses and the highest recorded temperature are totalled per configuration. Outcomes during incidents stay in the analysis. Unscored rows count as missing, never as passes or failures.

Every supported suite records `suite_sha256` in its rows, and the analysis checks it. Supported suites are `contracts` (outcome per fixture and mode), `recovery` (completed per scenario and policy), `longctx` (pass per fixture, language, target and depth) and the original `matrix` (pass per case, with the effort fixed by the configuration).

## Published validation run

[results/m10-b50/2026-12-21](../results/m10-b50/2026-12-21/README.md) is a real same-model matched comparison on the Intel Arc Pro B50. It covers reasoning on and off and KV cache f16 and q8_0 for gemma-4-E4B, with 2 ABBA repeats and the contracts suite. A test regenerates its analysis.

## Historical runs

`python3 -m benchmancer.configs historical results/2026-12-21/qwen4 results/2026-12-21/nemochonk-nano` reads the published exports unchanged. It marks them `provenance: historical, matched: false`. It recovers what the label states (revision, quantization, MTP) and what `protocol.json` states (output limit, budgets, requested efforts). Every other field stays `unknown`, which is nine fields for each run, including the suite digest. They cannot enter a matched comparison. Their reports, digests and the dashboard are untouched.

## Prepared R9700 matrix

[m10-r9700-matrix.json](../examples/m10-r9700-matrix.json) is ready for when the R9700 is free. It covers Qwen4 35B-A3B IQ3_XXS with MTP off and three-step MTP, crossed with low and high effort, over the original 50 tasks with a fixed wall clock. It has 3 ABBA repeats, 12 blocks and 600 attempts. Each block runs `benchmancer.matrix --efforts <level>` in a fresh directory after restarting the server with that configuration. Four matched comparisons isolate MTP at each effort and effort with and without MTP. The quantization comparison against Q4_K_M is declared but blocked, because those weights do not exist on the server. Before running, measure the 18 pending values of the four runnable configurations on the server: the weight and draft hashes, the deployed engine revision, the launcher arguments and the driver versions. Then run `validate` without `--allow-pending`. The blocked Q4_K_M configuration keeps its placeholders. The plan digest changes when those values are filled in, and the run index must use the new one.

## Defaults

- Repeats: 3 for fixed wall clock. Temperature 0 is not fully deterministic across server restarts. For a controlled budget, use 2 as a minimum. More repeats tighten the interval only when outcomes vary between repeats. More cases tighten it in every case.
- Order: `abba`, so each configuration runs as often early as late in the session.
- Thermal policy: record pauses and their duration per block. Do not discard or rerun a block because of an unfavourable outcome. A block may be rerun only after an infrastructure incident, recorded as such.
- Claims: only matched comparisons with enough discordant pairs support statements about a factor. Everything else is descriptive.
