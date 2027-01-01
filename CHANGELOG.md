# Changelog

## Unreleased

### LongServe results

- Publishes the exploratory 2027-01-01 R9700 sweep under `results/longserve/2027-01-01/`
  as aggregate rows only. The energy figures are GPU telemetry estimates with a 250 W
  configured power cap. `benchmancer.sweep_audit` recomputes energy independently,
  classifies failures from recorded evidence and rebuilds the public tables. It is
  not a `long*.py` module, so it leaves the verifier's module digests unchanged.

### LongServe memory design

- Adds [ADR 0001](docs/adr/0001-heterogeneous-memory-evaluation.md), a draft
  [heterogeneous-memory protocol](docs/longserve-memory.md) with a non-runnable sample plan, and a
  separate [Tintero observability proposal](docs/proposals/tintero-memory-observability.md).
  It records that the current Qwen4 backend reports no native KV format or tier; the source
  predicts Q8 for the sweep, but nothing recorded it. Design
  only: no Tintero change and no inference.

### LS-02 diagnostics (design only)

- Adds matched variants of lookup and absent. `_nostaging` and `_unrelated` rename
  competitors. `lookup_keyless` and `absent_keyless` remove competing keys. `_before`
  and `_after` place the same-ticket competitor 20 points from the target.
  `lookup_alias` (`live`) and `lookup_lexical` (`products`) change one record's wording.
  `lookup_aliasdef` defines `live` as production in its instructions, and
  `lookup_glossary` adds the same sentence to the unchanged case as a control.
  The first draft's `_mirror` variants remain but are not planned. Existing families
  are byte-identical to 0.2.0, pinned by a regression snapshot.
- Adds `benchmancer.longdiag` and the frozen protocol `ls02-diagnostics-4` in
  [examples/ls02](examples/ls02). It has a pilot of 68 waves (66 cold, 2 in a separate
  `cache-reuse` block), an evaluation of 1,380 waves in two self-contained blocks
  (4.20 h estimated) and a separate paired ES/EN subset of 560 waves (1.49 h), with run
  identity, parity limits, a cold-cache gate and 64 contrasts (6 primary, 37 secondary,
  21 exploratory ES/EN). The campaign is exploratory with 10 seeds per cell and is
  **not a statistical certification**. A certification subset (at least 30 disjoint
  seeds per cell, preregistered acceptance criteria) is specified but not frozen or run.
- Adds `benchmancer.ls02_analysis`, versioned separately. It covers outcome categories
  (including `format`, `value_format` and `calculation`), Holm and Benjamini–Hochberg
  adjustment, McNemar with Newcombe's paired interval, Fisher, and checks of run
  identity and parity. A non-answer (`UNKNOWN`, `N/A`, empty…) for an undefined `live` alias is
  `alias_convention`, and a cold wave without per-request cold-cache evidence is
  `cache_mismatch`; neither is scored, and a cell with more than 10% `cache_mismatch` is
  flagged. `drift` and `cache-gate` check ES/EN matching and the cache evidence of the
  pilot or of a closed block offline. An incomplete pilot fails the cache gate. `render`
  and `drift` can use a dedicated instance's exact tokenizer (`--url`), without
  generating, as the required gate before the ES window. See the [design](docs/longserve-diagnostics.md). No collection
  has been run.
- `longserve run --approved-plan SHA256` optionally refuses any other plan file.
  `longserve run` always refuses port 8086, the production endpoint, and `--deny-url`
  adds further endpoints.
- A request whose collector group is not `complete` (contaminated or unavailable history,
  guard events, no group row) is `group_invalid`: a failed attempt kept in the
  denominator, reported per cell and per contrast arm with a 10% flag, and a
  `cache-gate` failure.
- Verify runs recorded with 0.2.0 using the `v0.2.0` release. The module set has changed.

## 0.2.0 — 2026-12-27

### LongServe v1

LongServe is an optional suite for a dedicated local Tintero instance. The existing
50-task evaluation, published runs and standalone `longctx` suite remain unchanged.
LongServe uses Python 3.10+ and the standard library. Git supplies the pinned corpus.

- [#24](https://github.com/choruzo/Benchmancer/pull/24) adds a reproducible corpus,
  bilingual cases, exact edit boundaries and separate strict and content scores.
- [#25](https://github.com/choruzo/Benchmancer/pull/25) adds optional Linux host,
  process and AMDGPU sampling with coverage checks for energy estimates.
- [#26](https://github.com/choruzo/Benchmancer/pull/26) validates streaming replies
  and records cancellations on a loopback Tintero server.
- [#27](https://github.com/choruzo/Benchmancer/pull/27) rebuilds request and wave
  metrics offline, preserving failed and missing work.
- [#28](https://github.com/choruzo/Benchmancer/pull/28) runs concurrent plans, checks
  shared history and detects private receipts from other sessions or earlier waves.
- [#29](https://github.com/choruzo/Benchmancer/pull/29) verifies a closed collection
  against its recorded inputs and emits a reproducible receipt. Stable summation
  keeps the fairness calculation consistent across Python versions.

See the [installation and collection guide](docs/longserve.md), [offline example](examples/longserve_offline.py)
and [ten-request plan](examples/longserve-smoke.json). Store the exact collector,
plan, corpus and original run together in private storage. A receipt records integrity
and counts. Check the scores and completion counts separately. Use the matching collector
when reviewing earlier runs.
