# Proposal: LongServe physical campaign (LS-02, LS-03, LS-04)

> **Status: proposal only. Nothing here is authorised.** No window is approved, no
> instance is started and production is not touched. Each window below needs its own
> explicit operator approval, given after the pilot review and the independent reviews
> of the plans it runs.

This document consolidates the physical work designed offline in
[#35](https://github.com/choruzo/Benchmancer/pull/35) (LS-02 diagnostics),
[#37](https://github.com/choruzo/Benchmancer/pull/37) (LS-03 reasoning ladder) and
[#36](https://github.com/choruzo/Benchmancer/pull/36) (LS-04 heterogeneous memory). The
figures come from those designs and from the 2027-01-01 sweep
([#34](https://github.com/choruzo/Benchmancer/pull/34)). When a plan's frozen hash changes,
its row here must be updated before any approval request.

## Principles

1. **Pilot first.** A short bring-up window and a reduced pilot come before any
   multi-hour window. Nothing else is requested until both have been reviewed.
2. **Short windows.** Every window but W3 stays at or under 2.72 h pessimistic. Every block is
   self-contained: an interrupted window never splits a matched pair, and a block that
   stops is resumed or repeated as a whole, as each design states.
3. **Dedicated instance.** Every window runs on a dedicated Tintero instance with its own
   port, its own slots and `log` set. `longserve run` always refuses port 8086.
4. **No limit changes.** The 250 W power cap, memory limits, swap, thermal protections and
   preventive controls are never changed to make room for a window.
5. **Exploratory, not certification.** All campaigns use 10 seeds per cell. Certification
   is a later, separate subset of at least 30 seeds per cell with preregistered criteria.

## Host baseline (read-only, 2027-01-01)

| Item | Reading | Consequence |
|---|---|---|
| GPU | AMD Radeon AI PRO R9700, 34,208,743,424 B VRAM | one model instance at a time |
| Power cap | `power1_cap` = 250,000,000 µW, read natively | must read 250 W at the start of every block |
| Sweep VRAM | 26.9 GiB at rest, 28.4 GiB peak | the production service and a dedicated instance cannot coexist |
| Host RAM | 30.0 GiB total, `MemAvailable` about 9.9–10.5 GiB | LS-04 slot parking is blocked (see below) |
| Swap | 4 GiB, practically full (about 2.5 MB free) | pre-existing; not changed here. Server `VmSwap` stayed 0 in the sweep |
| Disk | 316 GB free on the benchmark volume | every plan below needs under 200 MB |

## Consequence for production

Because the GPU cannot hold two instances, **every window requires the production Qwen4
service to be stopped** for the window plus setup and teardown (about 10–15 min for stop,
dedicated-instance start, verification and restart). This document does not stop it;
the operator decides if and when.

## Windows

Durations are the designs' serial estimates and their ×1.5 pessimistic bounds. Energy is
an **estimate of GPU energy from native telemetry**, not a calibrated electrical
measurement: planned hours × the sweep's mean active GPU power (234–248 W by window;
245 W for the estimate, 248 W for the bound). It is an upper bound, because the planned
hours include margins and engine starts where the GPU is near idle (10–18 W). It is GPU
energy only; whole-server consumption was not measured. Incremental energy over idle
would be lower by about 4–7%, as in the sweep.

| # | Window | Plan (PR) | Requests | Hours (est. / ×1.5) | GPU energy, Wh (est. / bound) | Notes |
|---|---|---|---:|---:|---:|---|
| W0 | Bring-up and native checks | this document | 0 scored | 0.5 / 0.75 | under 190 | no quality data; see below |
| W1 | Reduced pilot | LS-02 pilot (#35) + LS-03 pilot (#37) | 68 + 46 | 0.36 / 0.53 | 88 / 131 | LS-02 pilot includes 2 `cache-reuse` probes |
| W2 | LS-02 core (32K) | #35 | 860 | 1.81 / 2.72 | 443 / 675 | |
| W3 | LS-02 length | #35 | 520 | 2.39 / 3.58 | 586 / 888 | longest block; split only at block boundaries |
| W4 | LS-03 primary (32K) | #37 | 650 | 1.79 / 2.68 | 439 / 665 | |
| W5 | LS-03 extension | #37 | 160 + 80 | 0.94 / 1.41 | 231 / 350 | ext-8k and ext-128k are separate blocks |
| W6 | LS-02 Spanish subset | #35 | 560 (280 EN + 280 ES) | 1.49 / 2.23 | 365 / 553 | separate approval, as decided |
| W7 | LS-04 KV F16 vs Q8 | #36 | 240 | 1.57 / 2.36 | 385 / 585 | needs W0 evidence of the KV start-up line |
| W8 | LS-04 prefix reuse off/on | #36 | 320 | 1.63 / 2.45 | 399 / 608 | cache-reuse experiment, never mixed with cold quality |
| — | LS-04 slot parking | #36 | 640 | 1.52 / 2.28 | 372 / 565 | **blocked**: RAM headroom (parking budget + 4 GiB) not available |

Totals without the blocked block: W0–W8 about 12.5 h estimated (18.7 h pessimistic),
roughly 3.1–4.6 kWh of GPU energy. Each LS-02 and LS-03 block may be its own window. W3
(3.58 h pessimistic) is the longest. Splitting it would need sub-blocks that keep each
8K/128K pair together, which is a protocol change to LS-02; until then it needs the
longest slot.

### W0: bring-up and native checks

Goal: establish on the dedicated instance the evidence the designs depend on, before any
scored request. Steps:

1. Record `power1_cap` (must be 250,000,000 µW) and the sensor interval.
2. Start the dedicated instance with the production model and settings, plus `log`.
   Record the engine binary and weights digests and the config digest.
3. Keep the engine's start-up stderr: the `Qwen4 KV cache: <mode> …` line gives the
   effective KV format natively. Until this line exists, results keep saying "Q8
   predicted, not verified".
4. Run `verify_longserve`-style health checks and two `cache-gate` probes (one cold, one
   repeated) to confirm that `cache_n`, `cached_tokens` and `prompt_n` are reported as
   the LS-02 gate expects.
5. Render every planned wave offline with the server's exact tokenizer files
   (`ladder render --tokenizer`, LS-02 renderer). This step needs no GPU and can run
   before W0.

### W1: reduced pilot

Runs the LS-02 and LS-03 pilots only. Reviewed before any further request:

- the LS-02 cache gate: zero failures allowed. On a failure the pilot stops, retention is
  disabled **on the dedicated instance only**, the effect is verified from per-request
  evidence (`cache_n` = 0, `cached_tokens` = 0, `prompt_n` equal to the rendered prompt,
  prefill rate within the gate), and the whole pilot is repeated. Spacing between waves
  never counts as evidence;
- parity limits, TTFT and prefill rates against the cost model;
- VRAM, `MemAvailable`, server `VmSwap` and power against the stop criteria;
- disk use per wave against the estimate.

## Stop criteria (every window)

Stop the window, record why, and report before any resumption:

- a safety incident or thermal pause;
- a `power1_cap` reading other than 250 W at the start of any block;
- server `VmSwap` above 0, or `MemAvailable` below 2 GiB;
- VRAM used above 30.0 GiB, or less than 1 GiB free after load;
- foreign traffic on the instance, or any sign that production traffic reached it;
- `cache_n` > 0 on a cold-cache wave;
- two consecutive invalid waves, or three consecutive waves with TTFT above twice the
  planned median for their window;
- elapsed time above 1.5 times the block estimate, or the end of the approved window;
- an effective engine state that is missing or does not match the plan.

Never stop, extend or repeat waves because of observed accuracy.

## Resumption

A stopped block is not resumed mid-block. After review, the whole block is repeated in a
new approved window with the same frozen plan and seeds, and the stopped partial run is
kept and reported as such. Completed blocks stand. Any change to cells, seeds, reserve
or order requires a new protocol version and a new freeze.

## Approval package per window

Each request for approval will contain: the frozen plan digests; request count and
estimated duration; expected RAM and VRAM; disk space; the swap state at that moment;
the need for exclusivity and the production downtime; the stop criteria above; and the
review status of the plan. No window is requested before W0 and W1 have been reviewed.
