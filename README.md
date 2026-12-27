# ![Benchmancer — Beyond tokens per second.](assets/benchmancer-banner.webp)

[![CI](https://github.com/choruzo/Benchmancer/actions/workflows/ci.yml/badge.svg)](https://github.com/choruzo/Benchmancer/actions/workflows/ci.yml)

Benchmancer tests whether an LLM agent can finish a software task under a fixed budget. It runs **50 Spanish-language tasks** against pinned revisions of [boltons](https://github.com/mahmoud/boltons), [more-itertools](https://github.com/more-itertools/more-itertools) and [Click](https://github.com/pallets/click). Bring a Chat Completions server and use the same tasks across inference engines.

**[Open the live results dashboard](https://choruzo.github.io/Benchmancer/)** · [Run guide in Spanish](docs/guide.es.md) · [Methodology](docs/methodology.md) · [Multidimensional scoring](docs/scoring.md) · [Opt-in suites](docs/methodology.md#opt-in-suites) · [Published results](results/2026-12-21/README.md) · [All 50 verdicts](results/2026-12-21/final.md)

## What gets scored

| Tasks | Count | What the agent has to do |
|---|---:|---|
| OpenCode repairs | 20 | Fix 10 single-scope bugs and 10 cross-module bugs without breaking existing tests. |
| Features and refactors | 15 | Implement 10 API changes and 5 refactors. Pass original tests and withheld regressions. |
| Planning | 5 | Locate a change in 384 commits, reproduce the bug and decide whether to prepare integration or roll back. |
| Delegation | 5 | Send two independent requests to specialists and reconcile their code and test findings. |
| Read-only support | 5 | Find the relevant revision, gather evidence and answer without attempting a write. |

The first 35 tasks run OpenCode in Docker. The last 15 use controlled tools backed by Git history and real pytest runs. A separate [pilot](results/2026-12-21/pilots.es.md) covers long context, constrained design, multi-step recovery and a blind human review exercise.

## First published run

AMD Radeon AI PRO R9700 · Tintero HIP · OpenCode 2.5.1 · one scored attempt per case and configuration

| Configuration | Passed | Median time per task | Timeouts |
|---|---:|---:|---:|
| Qwen4 35B-A3B · IQ3_XXS · low | 41/50 (82%) | 30.7 s | 1 |
| Qwen4 35B-A3B · IQ3_XXS · high | 42/50 (84%) | 33.3 s | 1 |
| NemoChonk Nano 95B-A7B · DMix-Q2_K · low | 39/50 (78%) | 48.0 s | 8 |
| NemoChonk Nano 95B-A7B · DMix-Q2_K · high | 32/50 (64%) | 95.3 s | 11 |

These scores describe the tested configurations. Speculative decoding differed between models. Thermal pauses during NemoChonk attempts counted against the time budget. See the [run notes](results/2026-12-21/README.md) before comparing speed or interpreting the effect of reasoning effort.

## Rebuild the report offline

Run from the checkout on Linux with Python 3.10 or later. The host runner uses the Python standard library. The following commands need no GPU, Docker, credentials or model server.

```bash
git clone https://github.com/choruzo/Benchmancer.git
cd Benchmancer
python3 -m unittest discover -s tests -v
run=results/2026-12-21
python3 -m benchmancer.matrix_report "$run/qwen4" "$run/nemochonk-nano" > /tmp/benchmancer-report.md
diff -u "$run/final.md" /tmp/benchmancer-report.md
```

## Explore results and export PNGs

[![Dashboard comparing success rate against seconds per success, the effect of higher reasoning, success by task family and failure causes for each configuration](assets/efficiency.png)](https://choruzo.github.io/Benchmancer/)

[GitHub Pages](https://choruzo.github.io/Benchmancer/) automatically includes new exports after CI passes on `main`. Add a completed model under `results/YYYY-MM-DD/<run>/` using [the publishing guide](docs/efficiency.md#publish-results-on-github-pages). The site compares compatible runs across dates and separates groups with different protocols or fixtures.

Generate a portable HTML dashboard from the two included runs. Open the file locally, select a model or compare both, filter by reasoning level and task family, then download a PNG of the comparison. The report works offline.

```bash
mkdir -p build-quality
python3 -m benchmancer.dashboard results/2026-12-21/{qwen4,nemochonk-nano} --out build-quality/index.html
```

[Efficiency and Prometheus guide](docs/efficiency.md) · [Measured GPU coverage and limitations](results/2026-12-21/README.md#retrospective-efficiency-analysis)

The dashboard relates successful delivery to time, output tokens and estimated GPU energy. The historical data supports energy comparisons on 18 common coding cases. New runs can attach optional GPU aggregates from Prometheus without putting monitoring credentials or raw samples in the reports. GitHub Actions also generates a downloadable report artifact without contacting a model or monitoring server.

## Check long-context serving with LongServe

[LongServe v1](docs/longserve.md) measures answer accuracy, time to first output and
throughput across concurrent sessions on a dedicated local Tintero instance. It is
optional and leaves the 50-task score unchanged. For standalone retrieval tests,
see [longctx](docs/longctx.md).

Start from the repository root with Python 3.10+ and run the offline checks.
They use synthetic data and local test servers. No weights or GPU are required.

```sh
python3 -m unittest discover -s tests -p 'test_long*.py'
```

Follow the [clean installation guide](docs/longserve.md#install-and-check-offline)
to build the pinned corpus and try the [offline example](examples/longserve_offline.py).
The [sample plan](examples/longserve-smoke.json) schedules ten requests in four
waves. Only the `run` command contacts the evaluation server. Keep raw runs private
and [verify a closed collection](docs/longserve.md#check-a-closed-collection) before
sharing aggregate results. See the [changelog](CHANGELOG.md) for recent changes.

## Evaluate a model

Use an isolated Linux host, a non-root account with local Docker access, Git and a standalone Linux OpenCode binary on `PATH`. Initial setup downloads the image dependencies and public repositories. Use a trusted endpoint that supports tools, streaming and `reasoning_effort` at both `low` and `high`. Supply the server root without `/v1`. Set `QUALITY_API_KEY` in the host environment if authentication is required.

```bash
docker build -t quality-opencode:local - < benchmancer/Dockerfile
opencode --version
export URL=http://127.0.0.1:8000 MODEL=my-model CONFIG='engine-revision quantization MTP-off'
python3 -m benchmancer.matrix --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --only indexed-set --efforts low --out build-quality/a
python3 -m benchmancer.matrix_report build-quality/a --partial
```

Replace the example endpoint, model ID and label with your own. Continue in the same directory to fill in the remaining attempts. Each model produces 100 scored records. Use a new directory for another configuration.

```bash
python3 -m benchmancer.matrix --url "$URL" --model "$MODEL" --label "$CONFIG" --out build-quality/a
python3 -m benchmancer.matrix_report build-quality/a > build-quality/a.md
# After running a second configuration in build-quality/b
python3 -m benchmancer.matrix_report build-quality/a build-quality/b > build-quality/paired.md
```

The runner skips completed verdicts, including agent failures. It retries interrupted attempts and infrastructure errors. Use `--limit 4` to cap new attempts in a batch. For an inexpensive pilot without OpenCode, Docker or a tokenizer endpoint, try the [direct API examples](docs/methodology.md#direct-api-pilot).

## Verify and share

```bash
docker pull python:3.12-slim
QUALITY_DOCKER_TESTS=1 BENCHMANCER_PROJECT_TESTS=1 python3 -m unittest discover -s tests -v
python3 -m benchmancer.export build-quality/a build-quality/public-a
```

The optional integration suite validates all 50 upstream fixtures and the synthetic Python grader without calling a model. Export writes a new directory containing the protocol and filtered score records. Review model names, labels and metadata before publishing. Keep raw runs, generated patches and tool transcripts private. [Isolation, scoring and export details](docs/methodology.md) · [Attribution](THIRD_PARTY_NOTICES.md)
