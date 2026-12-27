# How Benchmancer evaluates an agent

[Quick start](../README.md) · [Guía en español](guide.es.md) · [Example run](../results/2026-12-21/README.md) · [Multidimensional scoring](scoring.md)

## Reconstructing the tasks

[repairs.py](../benchmancer/repairs.py) contains the three original repair cases. [projects.json](../benchmancer/projects.json) supplies 47 more. Each entry identifies an upstream commit, source paths, test targets, family and Spanish issue description. Git fetches a bare clone of each repository into `build-quality/oc` on first use. Reuse that cache and the same Docker image across models.

For each revision the runner extracts the first parent into a temporary directory. It checks three conditions in separate containers before scoring the agent.

1. The selected original pytest targets pass on the parent.
2. Substituting the later test files reproduces a failure.
3. Applying the upstream source changes makes the later tests pass.

The optional project integration test also runs the repaired code against the original tests for all 35 coding tasks. To add a case, pin its revision and allowed paths, supply a concise issue, then check these controls and update the inventory tests. Preserve prior protocols when publishing a changed suite.

## Code delivery

OpenCode sees a fresh copy of the parent tree without Git history, the original visible tests and the issue. Changes must stay in the listed files. The grader rejects new or deleted files and links. It reapplies allowed changes to clean copies, runs the original and updated tests separately, and compares counts with the controls. Each test phase allows 40 seconds.

A valid patch gets `patch_status=pass`. A successful task also requires a final response and a clean agent exit within the request and wall-clock limits. A model can produce a valid patch and still time out. Repository preparation and external grading are outside the agent timer. Request counts include auxiliary requests such as title generation. One request may invoke multiple tools.

## Controlled workflows

The other 15 tasks use [workflows.py](../benchmancer/workflows.py) directly. Git history, diffs and pytest diagnostics are real. The state machine simulates integration steps. It cannot deploy code.

| Family | Evidence checked |
|---|---|
| Planning | Select the correct revision, execute checks in order and choose the correct terminal action based on compatibility. |
| Delegation | One independent call sees code changes and another sees failing tests. Both specialist reports and the final answer must agree with the reference. |
| Assistance | Inspect history, affected files, reproduction and validation. The final answer must identify the specific revision and test results. An attempted write is recorded even if the agent later recovers. |

## Comparing runs

Use Python 3.10+ on Linux. The checkout needs no host dependencies beyond the standard library for reporting. To install the runner into an existing virtual environment, run `python3 -m pip install .`. Keep the checkout for the tests, Dockerfile, reports and documentation.

| Setting | OpenCode | Workflows |
|---|---|---|
| Reasoning effort | low and high | low and high, including specialists |
| Temperature and output cap | 0 and 8,192 tokens per call | 0 and 8,192 tokens per call |
| Budget | 40 requests, 360 s per task | 18 requests, 16 actions, 180 s per HTTP request |
| Input | OpenCode advertises a 65,536-position context | History plus evidence requested by the model |

The runner alternates effort order between adjacent tasks. Model order is up to the operator. Record the engine revision, quantization and speculative decoding settings in `--label`. For controlled comparisons across these settings, declare them in a [configuration matrix](configs.md). Verify that the server honors each effort. Reuse the same image ID and OpenCode version. The Dockerfile pins pytest, while the base image tag and OS packages can change. Keep the built image for exact environment reuse.

Each run directory has a protocol manifest, an exclusive file lock during execution and atomic per-case results. Changing the protocol or model requires a fresh directory. Two infrastructure errors stop the current invocation. Resolve the cause and rerun the same command. An incomplete report requires `--partial` and uses the intersection of scored cases across all columns. Reports reject mismatched protocols, duplicate configurations and mismatched fixture hashes for the same case and effort.

The paired table counts gains, ties and losses for the second configuration relative to the first. Ties include shared failures. Time includes failed deliveries. Reported output is summed across calls, including specialists. Missing usage makes the sum a lower bound. A length finish counts a truncated call even if the agent later completes the task.

The strict verdict remains the primary score. Records also carry versioned dimensions beside it: semantic correctness, format, workflow evidence, tool reliability, patch validity, policy, budget and completion, plus a list of failure reasons. A valid patch delivered after the time limit and correct JSON wrapped in prose stay strict failures but no longer look like wrong answers. Unknown is reported separately and never counts as a pass. See the [scoring protocol](scoring.md).

Public Python projects can be present in training data. The suite samples three repositories, covers selected tests and uses Spanish instructions. A single pass cannot establish a general ranking. A passing refactor may still allocate excessive memory. The pilot and the [perf suite](perf.md) measure that risk separately.

## Opt-in suites

These suites are versioned separately and never change the 50-task scores or the pilot. Each keeps its own records.

| Suite | Measures | Protocol |
|---|---|---|
| `benchmancer.contracts` | Structured output and tool-call reliability, with syntax, schema and semantics graded separately | [contracts v1](contracts.md) |
| `benchmancer.recovery` | Recovery from scripted tool and integration faults, comparing the strict no-retry policy with bounded feedback | [recovery v1](recovery.md) |
| `benchmancer.perf` | Time, allocation and RSS of functionally equivalent code against reference implementations | [perf v1](perf.md) |
| `benchmancer.longctx` | Retrieval, calculation and instruction retention as context grows, in matched Spanish and English | [longctx v1](longctx.md) |
| `benchmancer.longserve` | Exact rendered lengths, concurrent sessions, SSE timing, quality and optional Linux resource traces on Tintero | [LongServe v1](longserve.md) |
| `benchmancer.configs` | Matrix manifests for quantization, KV cache, MTP and reasoning, with matched-comparison validation and paired analysis | [configs v1](configs.md) |

LongServe records a manifest and four JSONL files, plus two files when sampling is
enabled. A wave is one scheduled group of sessions. Report planned requests, actual
submissions, valid waves and graded successes separately. Keep repeated seeds,
shared histories and follow-up turns together when comparing configurations.
The [ten-request example](../examples/longserve-smoke.json) exercises collection and
[offline verification](longserve.md#check-a-closed-collection). It is too small to
establish a quality threshold or a service latency percentile.

## Direct API pilot

This subset exercises planning, constrained design, assistance, delegation and recovery with a Chat Completions server. It uses no Docker, OpenCode or tokenizer route.

```bash
mkdir -p build-quality
python3 -m benchmancer --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --only plan diseño asistencia delegación flujo --out build-quality/pilot.jsonl
python3 -m benchmancer.report build-quality/pilot.jsonl
```

Use a new file each time. For a full pilot, pull `python:3.12-slim` for the two synthetic coding exercises. Supply `--records 195 796 3202` for the published ledger sizes, or use `--context 4096 16384 65536` with a compatible `/tokenize` endpoint. Reuse record counts across models to keep the data identical. Check the context fits each model. The open design response requires human review. See the [blind review rubric](guide.es.md#revisión-de-diseño-abierto).

## Rechecking the OpenCode pilot

The standalone OpenCode runner writes patches in a separate layout from the resumable matrix. Use a fresh directory. The probes require the locally retained patches.

```bash
python3 -m benchmancer.opencode --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --only indexed-set numeric-range barrel-list --out build-quality/repairs
python3 -m benchmancer.probes build-quality/repairs --memory
```

The probes compare 60 iterable combinations, 210 large range pairs and 1,740 slice deletions with independent oracles. The memory probe measures the median peak Python allocation across five measurements during deletion, excluding list construction. It measures neither model memory nor VRAM.

## Isolation and data handling

Run on a disposable evaluation host. Docker runs the agent as the invoking non-root user with the network disabled, a read-only root filesystem, a temporary working tree and resource limits. A loopback bridge connects to a host Unix socket. The host gateway sets the model and generation options and forwards Chat Completions to the chosen server. The server sees prompts and may receive repository content. Only use an endpoint you trust. Hardware monitoring and cooling policies are operator responsibilities.

Raw run directories can contain model output, generated code, tool results and logs. Keep them outside version control. To export a completed model, run `python3 -m benchmancer.export build-quality/a build-quality/public-a`. The output is read-only for the matrix runner.

- `protocol.json` holds the labels, versions, task definitions and budgets.
- `scores.jsonl` has one row per case and effort. It keeps identifiers, fixture digests, settings, verdicts, elapsed seconds, test counts when available and a violation flag. The reduced trace holds finish reasons and token counts. The export excludes messages, working directories, patches and diagnostics. Newer records add a whitelisted `scoring` object with categorical dimensions and reason codes.
- An optional `scoring.json` sidecar holds audited dimensions for a published run. It is bound to the scores and holds no answers. Semantic review logs, rubric scores and reviewer notes stay private.
- Review labels and metadata before sharing. The paired report accepts both raw run directories and exports. A filtered export supports score verification but cannot replay the original agent session.
