# LongServe v1

[Methodology](methodology.md) · [Collector](../benchmancer/longserve.py) · [Cases](longserve-cases.md) · [Client](longserve-http.md) · [Metrics](longserve-report.md) · [Sensors](longserve-sensors.md)

Use this opt-in suite to test a **dedicated local Tintero server**. It makes real Chat Completions requests, including concurrent generations. It uses Python 3.10+ and the standard library. The [longctx v1](longctx.md) fixtures and scoring remain independent.

## Reproduce a run

For an offline check, run `python3 -m unittest discover -s tests -p test_longserve.py`.
The example below schedules ten generation requests. Use a disposable evaluation instance with
no other traffic. Collect only after reviewing the model, capacity and isolation of
that instance. Keep the output directory private.

The Git checkouts need to contain Tintero `75685722ab624018623816ef73cbcace7918d094` and Benchmancer `1c33903272d459e685135d280851744678f947d9`. The generator reads blobs from those objects, so uncommitted code and local documents never enter the corpus. Run from the Benchmancer checkout.

```bash
mkdir -p build-quality
python3 -m benchmancer.longserve corpus --tintero ../tintero --out build-quality/sources.json
cat > build-quality/plan.json <<'JSON'
[
  {"id":"start","split":"pilot","block":"startup","seed":17,"window":8192,"family":"lookup","depth":5},
  {"id":"cold","seed":880,"window":16384,"family":"join","depth":75,"lang":"es"},
  {"id":"wave","seed":31,"window":32768,"family":"handoff","depth":25,"sessions":4,"shared":true,"cache":"observe"},
  {"id":"turn","seed":31,"window":32768,"family":"handoff","depth":25,"sessions":4,"shared":true,"turn":1,"cache":"observe"}
]
JSON
python3 -m benchmancer.longserve run --url http://127.0.0.1:18763 --model qwen4 \
  --corpus build-quality/sources.json --plan build-quality/plan.json \
  --profile q8-mtp3 --out build-quality/run-01
python3 -m benchmancer.longserve report build-quality/run-01 --out build-quality/run-01/summary.json
```

Set the URL, model and profile to match your instance. Use the root URL without `/v1`. The collector only connects to loopback, sends no credentials and performs no redirects or automatic retries. Use `--effort low` for Glimmer. The default `none` uses Inkling's two native text markers when the API omits them from `/tokenize`. The collector resolves the IDs from that tokenizer and records them. Disable tool execution on the benchmark server. The corpus contains quoted source code. Never evaluate generated commands.

Keep the corpus local. Its sources include both repositories' documentation, test files and code. Respect their original licenses. The corpus file contains line ranges, original blob IDs, cleaned excerpts, verified facts and the SHA-256 of each filtered Git inventory. The manifest identifies the exact corpus and collector files. Use a fresh destination for each collection. After a failure, retain the partial run and use a new run ID. Restart an interrupted edit or handoff pair with its first wave. A second turn needs its original in the same run.

## Plan

Each list item describes a wave. Give each wave a unique nonblank `id` without slashes.
Keep the same seed, depth, language, family, session, split and turn to repeat a logical
task at another length. Use distinct seeds to measure new instances. Changing language
translates the task and preserves the records and oracle. Repository text stays in its
original language.

Put each follow-up immediately after its preceding turn, starting at zero. Keep the
family (edit, agents or handoff), seed, language, depth, sessions, shared flag, split,
window, reserve and optional edit boundary fixed. An explicit boundary requires the pair
0 and 1 in the same plan. Both prompts must use the same source offset and first
differ at the requested token. Shared histories require identical messages before
the private turn and at least 90% common rendered tokens within a multi-session wave.

Before each submission the runner rechecks the model, context, serving capacity,
idle state and request counter. It stops on unexpected traffic, missing history or a
failed drain. These checks detect some interference and cannot enforce exclusive access.
After a planned disconnect, the runner waits up to 60 seconds for an idle signal.
This additional observation time is reported separately from the client request time.

| Field | Meaning |
|---|---|
| `window`, `reserve` | Total positions including template and the output budget. Reserve defaults to 512. The 8K through 1M design uses powers of two from 8,192 to 1,048,576. |
| `family` | `lookup`, `absent`, `lookup_distinct`, `absent_distinct`, `revision`, `multi2`, `multi4`, `multi8`, `join`, `manual`, `code`, `agents`, `handoff`, `edit` or `diagnose`. |
| `depth` | First requested anchor as an integer percentage. The standard sweep is 5, 25, 50, 75 and 95. Additional records have independent positions. |
| `seed`, `lang`, `split` | Integer seed, `en` or `es`, and `pilot` or `eval`. Files split by content hash. The specific code and manual facts are reserved for evaluation. |
| `sessions`, `shared`, `turn` | 1, 2, 4 or 8 clients. A shared `agents` or `handoff` transcript ends with a distinct private task per role. Vary `turn` to replace the receipt. Transcripts are deterministic replays. |
| `cache` | `cold` requires zero reused tokens, `warm` at least 80% of the rendered prompt, `observe` records the actual hit. A hit alone cannot establish the storage tier. |
| `boundary` | For `edit`, align the first numeric REF to this exact token index within the requested depth tolerance. Verify `previous_prefix` against the intended edit. |
| `block`, `stagger_ms`, `cancel` | Group label, per-client delay after the barrier and optional disconnection of the first participant at intermediate `prefill` progress or after three visible `decode` deltas. Verify STOP independently before asserting native cancellation. |

The renderer tokenizes each final chat with the active template. It rejects input lengths above `window − reserve`, deficits of 0.5% or more, ambiguous anchors and position errors above one percentage point. An unsupported window is recorded without submission. A submitted request must reconcile the count against both usage and `prompt_n + cache_n`.

The `_distinct` controls change only the first letter of each distracting ticket. The target, task, source order and oracle stay fixed. For a paired analysis verify that the tokenizer preserves the length and anchor offsets. Treat the two versions as one instance.

The grader checks one JSON object with the correct keys and string values. It rejects duplicate keys, extra text and foreign receipts. A receipt from another session or an earlier turn stops collection. The report retains the failed wave as invalid. Content accuracy additionally permits a single Markdown fence and scalar numbers with the correct spelling. Precision, recall and F1 use key–value pairs. A truncated answer never passes even when the visible answer looks correct. Preserve strict, content and truncation results separately.

`diagnose` pairs an incident with a competing suggestion and lines from the real manual and parser. It requires the setting, default, minimum new value and both reference IDs. The extra `explanation` must be a nonempty string for strict or content success. F1 covers only the five factual fields. Grade the prose separately using a rubric fixed before generation, with response IDs that hide the system and window. Do not equate the presence of prose with a correct diagnosis.

## Clocks and output

* `manifest.json` records the plan, hashes, options, effective limits, active slots, platform and sensor coverage. Keep the engine binary, weights, flags and build inventory next to it.
* `cases.jsonl` contains sources, answer keys, anchor positions and message and token hashes. `requests.jsonl` stores the visible answer, score, usage, timings and monotonic timestamps. `events.jsonl` keeps event time, kind and length or progress. It discards reasoning text.
* `groups.jsonl` preserves the wave, observed cache counts via its requests, group timing, history checks and optional expert traffic. Concurrent expert deltas may overlap, so the collector suppresses them. Offered and accepted speculation counts are combined before division.
* `report` checks identities, traces, timing counters, scores and cross-session receipts. It derives metrics for individual requests and whole waves. A wave exceeding serving capacity is a burst. Sampled active requests and queue depth are separate from submitted concurrency.

TTFT starts just before the connection and ends at the first nonempty generation delta. Visible latency ignores reasoning and tool deltas. Chat template and network costs are included. A fragment may contain several tokens. A server may also withhold reasoning, particularly Glimmer. The report keeps the server's own decode rate separate. Its denominator varies by engine. For an independent native trace, use the time from the first to last token with numerator `N−1`.

The client rate is output tokens divided by elapsed time. The wave rate divides total output by the interval from first submission to last completion, including queueing and prefill. A wave with errors, truncation or a cache mismatch is excluded from successful latency and throughput distributions. The report retains individual failures and exposes planned and valid counts. The percentiles use nearest rank. Treat p95 below 200 requests and p99 below 1,000 as exploratory. Repeats and siblings are correlated. Never use them as independent evidence for a quality gate.

Use `planned_requests` for the scheduled population and `attempts` for HTTP writes
completed by the client. `individual_passed` counts valid graded responses even when
another participant fails. `passed` credits them only in valid waves. A completed
stream can still be truncated. `observed_seconds` includes submitted failures.
The other timing distributions require valid waves. `completion_per_decode_s` divides
the HTTP output count by the server's generation clock. Keep it separate from
`server_decode_tps`, which uses the server's own numerator when provided.
See [metrics](longserve-report.md) for missing repetitions and draft denominators.

The depth table counts a missing or cut answer on an attempted lookup as a failure. A repeated seed can pass only if every attempt passes. An unsent seed is reported in the plan count and prevents certification. An empty cell has no confidence interval.

## Optional host sampling

Pass `--server-pid PID` and `--bdf 0000:03:00.0` on a Linux AMDGPU host after checking the actual process and PCI address. `--no-probe` is the matched overhead control. The default period is 100 ms with five seconds of padding before and after the run. The queue sampler uses at least 250 ms. Raw samples are in `resource-samples.jsonl` and `activity.jsonl`.

VRAM is device-wide. Summed process-tree RSS can count shared pages more than once. Available memory and swap are machine-wide. Energy integrates the reported GPU power over the group interval with interpolated edges and the trapezoid rule. Missing bracketing samples, fewer than two inner samples, missing sensor readings, an edge gap above one period or a gap above 1.5 periods invalidate the estimate. The value includes idle power. A GPU power cap, PCIe link width and expert upload counters cannot supply missing power or link-byte measurements.

## Check a closed collection

Keep the original plan, frozen corpus and version of the collector separately.
Use the same model identifier, profile label and effort level as in the run.

```sh
python3 -m benchmancer.verify_longserve build-quality/run-01 \
  --corpus build-quality/sources.json --plan build-quality/plan.json \
  --model qwen4 --profile q8-mtp3 > build-quality/receipt-01.json
```

Keep the original directory name when moving a collection. The name is its run ID
and can collide. Archive the receipt separately, recompute it on the same files
and use `cmp` to compare the two copies. Verify only closed, private directories.
If a group is missing, use the ordinary report to inspect the interrupted run.

The verifier cross-checks the manifest, pinned corpus, plan, health model and
ready flag. It derives the answer keys, reference IDs and source order independently
of the saved scores. It checks the shape of render digests without re-tokenizing.
It hashes the five required files, both sample files when enabled, the derived
report and the verifier. A changed sensor file can still be internally consistent.
Compare `recorded_sha256` with a previously retained receipt to detect such changes.

Read `planned_requests`, `submitted`, `valid_groups`, `individual_passed` and `passed`
alongside the request and group status counts. A closed run may contain preparation
failures, unsupported windows, failed or truncated responses and incorrect answers.
Verification success does not imply a passing score, complete submission, or proof
that a server executed a specific model.

`benchmancer_base` identifies the public source snapshot used for the **corpus**.
The collector check uses the installed `long*.py` files (including `longctx.py`).
Preserve the full checkout and Python environment for other dependencies. Record
the binary hash, model hash, hardware and actual native settings independently.

The report uses `math.fsum` for both sums in Jain's fairness index. Python versions
can otherwise disagree in the last bits of the same captured wave and produce
different report digests. The analysis module is also part of the recorded module
set. Use the matching collector for earlier runs and never rewrite their manifests.

Run `python3 -m unittest discover -s tests -p test_longserve.py` to exercise
receipt reproduction and negative controls offline.
