# Efficiency, telemetry and offline reports

## Generate a dashboard

From the repository root, run the following command and open the HTML file directly in a modern browser. It contains all its data, CSS and JavaScript. No server, CDN, GPU or Prometheus connection is needed to view or export a report.

```bash
mkdir -p build-quality
run=results/2026-12-21
python3 -m benchmancer.dashboard "$run/qwen4" "$run/nemochonk-nano" --out build-quality/index.html
python3 -m benchmancer.dashboard "$run/qwen4" --out build-quality/qwen.html
```

Supply one or more run directories, either original or filtered exports. Each needs scored attempts at both effort levels. The page compares the intersection of scored problems. Select a model, effort or family to change the comparison. The PNG button downloads the current comparison, including the sample size and scope. Include the quantization, engine revision and MTP setting in the matrix runner’s `--label`. The dashboard displays that label in the chart legend, the advanced metrics and every PNG export, next to the run date. Review it before sharing.

The page reads from top to bottom:

- Four cards name the visible configuration with the most successes, the lowest median time, the lowest GPU energy per success and the fewest output tokens per success.
- *Precisión frente a coste* plots the success rate against seconds per success. Circle area grows with GPU Wh per success. A hollow circle means no comparable energy. A dashed line joins the low and high runs of the same model.
- *¿Compensa razonar más?* shows how the success rate changes from low to high for each model, with the tasks that improved and regressed. It needs both effort levels visible.
- *Aciertos por familia* and *¿Por qué fallan?* break results down by task family and by verdict, such as timeouts, exhausted request budgets or failed hidden tests.
- *Métricas avanzadas* keeps the correlations and power coverage. The attempt table lists every case with its GPU measurements.

Each model gets its own hue, light for low and dark for high. Both the dark and light themes export to PNG.

## Add Prometheus measurements

The runner records a local Unix start time inside the timed agent stage. It measures elapsed time using the monotonic clock. Collection runs after scoring, outside the agent timer. Prometheus must already be scraping the correct GPU and retaining data for the entire run. Synchronize clocks and avoid concurrent GPU workloads. Configure the scraper before starting a new benchmark. Short tasks benefit from a shorter scrape interval when the exporter also updates frequently.

1. Copy [the AMD configuration](../examples/r9700.json) to a private location. Set the actual scrape interval in seconds and adapt each raw gauge selector to identify exactly one device. Use a distinguishing card, host or device label if several series match. Multiple series or zero series raise an error.
2. Provide power in watts. Optional metrics are hotspot temperature in °C, used VRAM in MiB and graphics activity in percent. Check units at the exporter. Use raw selectors without a range or aggregation. Remove unavailable optional metrics.
3. After the last scrape, run the following commands. Set `BENCHMANCER_PROM_TOKEN` only for the collection process if the trusted endpoint requires a bearer token. Use HTTPS for remote authenticated endpoints.

```bash
python3 -m benchmancer.export build-quality/a build-quality/public-a
python3 -m benchmancer.telemetry build-quality/a --url http://127.0.0.1:9090 \
  --config examples/r9700.json --out build-quality/public-a/telemetry.json
python3 -m benchmancer.dashboard build-quality/public-a --out build-quality/report.html
```

The optional file must be named `telemetry.json` next to the protocol. A fingerprint ties the measurements to the model, configuration, scored fixtures, verdicts and durations. Recollect after resuming a partial run. The collector refuses to overwrite a file. The output omits sample timestamps, queries, host labels, credentials and raw series. Keep the start times and monitoring configuration private.

For previous runs without recorded starts, `--starts file.json` accepts a JSON object mapping every scored key such as `low/indexed-set` to a Unix timestamp in seconds. Only use this option with independently verified attempt boundaries. The exported timing source becomes `reconstructed`. Never infer a start from a score file copied later.

## Reading the numbers

- Time per success divides the sum of all timed attempts by successful deliveries. Failed attempts consume the budget too. The median includes all scored attempts. Output tokens per success use the same denominator. A ≥ symbol marks missing usage. Tokenizers differ.
- Power and GPU activity are sample means. Hotspot temperature and VRAM use sample maxima. Each metric requires at least two finite samples in the half-open attempt interval. The first and last sample must be within one scrape interval of their boundary. Gaps over 1.5 intervals invalidate that metric. Missing values remain unavailable.
- Estimated GPU Wh equals mean package watts multiplied by elapsed seconds and divided by 3,600. This approximation includes idle periods and thermal pauses inside the measured window. It excludes CPU, other devices, setup and external grading. Short bursts, exporter smoothing, clock offsets and other GPU work can distort attribution.
- The energy comparison uses only cases with valid power in **every visible configuration**. Total Wh on those cases is divided by successes on the same cases. Changing a filter can change the denominator. A zero denominator produces a dash. Avoid comparing values from different subsets.
- The point-biserial correlation is Pearson correlation between a continuous measurement and the binary verdict (success = 1). Negative values mean successful attempts tended to use less of that resource. Time uses all shared scored cases. Energy uses the common measured subset. With fewer than three observations or no variance the coefficient is undefined. These are exploratory associations. Task difficulty, timeouts, cooling pauses and selective measurement coverage can drive them.

## Automation

[GitHub Actions](../.github/workflows/ci.yml) runs on pull requests, pushes to main and manual dispatch. The offline jobs exercise Python 3.10, 3.12 and 3.14, install the package, regenerate the Markdown report and build the HTML from the published fixtures. Download the `benchmancer-report` artifact from a successful run. Chrome also exercises filtering and exports one comparison and one single-model PNG to that artifact. A separate Docker job exercises the sandbox and the 50 pinned project controls. These jobs access public package, image and Git repositories. They need no inference API, GPU, private Prometheus instance or service credentials.

## Publish results on GitHub Pages

[Live results](https://choruzo.github.io/Benchmancer/) are built from the repository. No server, API key, model list or edit to a workflow is needed to add a model.

1. Complete both reasoning levels on all 50 tasks. Use a distinct run folder under the ISO date. Include quantization and engine details in the original run label.
2. Export locally, then optionally attach GPU aggregates. Review the metadata before committing. Everything committed to this repository is public.

```bash
dest=results/$(date +%F)/my-model-quant
python3 -m benchmancer.export build-quality/a "$dest"
# Optional, if Prometheus data is available
python3 -m benchmancer.telemetry build-quality/a --config examples/r9700.json --out "$dest/telemetry.json"
# Build into a fresh directory to inspect index.html before publishing
python3 -m benchmancer.pages results --out build-quality/site-preview
```

3. Commit only the filtered `protocol.json`, `scores.jsonl` and optional `telemetry.json` in the run folder. Submit a pull request. CI builds the site and opens each generated page in offline Chrome. Incomplete matrices, unfiltered records or inconsistent telemetry block deployment. The original run is also checked separately as a fixed regression fixture.
4. After the change reaches `main`, the CI workflow deploys only the generated HTML through the `github-pages` environment once all checks pass. To rebuild without another commit, dispatch Benchmancer CI on `main`. Publishing uses GitHub Actions as the Pages source. The old `gh-pages` branch is a historical snapshot.

Each folder contributes a low/high pair. Runs with identical protocols (except model and label) and matching per-case fixture digests share one comparison. A different environment or changed inputs create a separate group accessible through the group selector. The most recent group opens first. A group can include multiple dates. Repeated runs remain separate and retain their date. Use a new label for repeated configurations on the same day so readers can distinguish them.
