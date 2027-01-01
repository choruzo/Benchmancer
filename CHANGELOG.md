# Changelog

## Unreleased

### LS-03 evidence-grounded task ladder (offline)

- Adds `benchmancer.ladder` with eight families (`chain`, `impact`, `aggregate`,
  `conflict`, `claims`, `regression`, `consolidate`, `continuity`). They cover the N2–N5
  capabilities that the [coverage review](docs/longserve-ladder.md#coverage-review)
  found partial or missing. Each family has a paired `_plain` distractor control.
  `chain`, `conflict` and `consolidate` also have a `_gap` abstention control.
- Oracles are computed from a structured world, never from prompt text. Text-only
  solvers in the tests reproduce every answer key. The grader scores format, facts,
  decision, evidence (missing, wrong, fabricated), abstention and leaks separately.
  Explanations use the pinned rubric `ladder-rubric-1`.
- Versioned as `ladder-1`, outside `long*.py`. v1 and LS-02 families, module digests and
  receipts are unchanged. Adds a frozen pilot and evaluation plan in [examples/ls03](examples/ls03).
  The [physical campaign](docs/longserve-ladder-campaign.md) awaits operator approval.
  No collection has been run.

### LS-02 diagnostics (design only)

- Adds matched variants `lookup_nostaging`, `lookup_mirror`, `absent_nostaging`,
  `absent_unrelated` and `absent_mirror`. They separate the same-ticket staging
  competitor, suffix near-matches, true absence and the competitor's position.
  Existing families are byte-identical to 0.2.0, with a regression snapshot.
- Adds `benchmancer.longdiag` and a frozen pilot and evaluation plan in
  [examples/ls02](examples/ls02). The analysis runs offline and reports outcome
  categories (including format errors), paired McNemar and unpaired Wilson and
  Newcombe contrasts, and tokenization parity. See the [design](docs/longserve-diagnostics.md).
  No collection has been run.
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
