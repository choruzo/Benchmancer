# LongServe host samples

[longprobe.py](../benchmancer/longprobe.py) is an optional Linux sampler. Importing it starts no
threads. It reads counters without changing clocks, power limits or device settings. Supply a
client for a dedicated local server. Run the synthetic tests from the repository root.
They require neither a GPU nor a server.

```sh
python3 -m unittest discover -s tests -p test_longprobe.py
```

- Pass the server PID to include descendants, or omit it to leave process totals unavailable.
  The sampler refreshes the tree every 50 samples. RSS sums can count shared pages more than
  once. A missing process reading leaves that total unknown.
- For GPU readings, check the device's PCI address first. Use a lowercase address such as
  `0000:03:00.0`. The sampler checks the AMD vendor ID. A power reading requires one unambiguous
  `power1_average` under that device. It is measured in microwatts.
- Choose a period from 0.02 to 5 seconds. Queue sampling runs at most four times a second.
  The queued peak uses available waiting counts. The active peak needs both counters from
  the same sample and uses `in_flight - waiting`. Unknown values stay null.
- Start the sampler before the first measurement. Call `stop()` in a `finally` block, then
  `save(directory)` once in a fresh directory. It joins the workers, takes one final host
  sample and writes `resource-samples.jsonl` and `activity.jsonl` in exclusive mode. Keep
  incomplete runs separate. Treat device and process information as local diagnostics.

## Coverage

Use timestamps from the same monotonic clock, in nanoseconds. `resources` reports peaks from
samples in the closed interval. Energy requires at least two samples inside that interval
and another sample strictly outside each end. It interpolates power at both edges and
integrates the covered trapezoids in joules. A gap over 1.5 periods, non-increasing times,
an edge farther than one period away, or missing power leaves energy unavailable. See
`energy_status` for `gap`, `edge_gap`, `no_sensor` or `insufficient_samples`.

A sampled peak can miss short spikes. These measurements do not establish whole-system
energy, per-session energy or PCIe bytes. Compare against a run with sampling disabled
before drawing conclusions about overhead.

## Offline audit

[sweep_audit.py](../benchmancer/sweep_audit.py) audits a closed run without changing it. It
integrates the power samples again with its own code and fails if coverage disagrees with the
collector. It then separates total GPU energy from energy above idle references taken before and after the sweep, labels each
single-key or multi-value answer from the records in its own context, and writes sanitized rows.
The published tables are rebuilt from those rows alone:

```sh
python3 -m benchmancer.sweep_audit audit RUN_DIR --corpus CORPUS --receipt RECEIPT --out NEW_DIR
python3 -m benchmancer.sweep_audit analyze NEW_DIR
```

The module name deliberately avoids `long*.py`, so existing receipts still verify. See the
[2027-01-01 sweep](../results/longserve/2027-01-01/README.md) for an example.
