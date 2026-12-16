# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

Hardening work on the 2.1.0 line. Entries summarize themes rather than every
commit; see the git history for the granular changes.

### Added

- **Honest evaluation:** evaluation modes are separated into a fixture smoke
  test, a live bounded-agent run, and a Stage 1 single-pass assessment, with
  documented metric definitions (`docs/evaluation.md`). Ground-truth IDs are no
  longer injected into agent prompts, pass criteria account for precision, and
  calibration/HITL false-clear reporting is described explicitly.
- **Evaluation depth:** action-proposal validity/duplicate metrics, a
  multi-seed variance sweep (`--seeds`), an end-to-end tool-output injection
  test, and a committed offline baseline (`docs/eval_baseline.md`).
- **Fail-closed HITL:** missing evidence, ungrounded citations, or a missing
  confidence value require human review instead of auto-clearing.
- **Auth and rate limits:** console API token authentication with a
  loopback-only default, plus configurable request rate and body-size limits
  for shared deployments.
- **Action lifecycle:** unique action IDs, explicit pending/approved/rejected
  transitions, persisted operator decision notes, and an audit trail.
- **Storage hardening:** locked dataset writes, per-run dataset snapshots,
  corrupt-store quarantine, unique atomic temp files, and cached store
  summaries for health checks.
- **Agent and tool correctness:** order-status-aware deterministic checks,
  multi-level BOM traversal, stricter ID grounding, and removal of
  argument-derived "verified" citations.
- **Job runtime:** bounded background job execution, cancellation, and an
  explicit single-process deployment limitation, plus a wall-clock deadline for
  Stage 2 investigations.
- **Frontend hardening:** safer escaping of IDs in the console, CSP-friendly
  markup, visible scenario controls, and fetch error handling.
- **Docs and project hygiene:** `docs/architecture.md`, `docs/operations.md`,
  `docs/evaluation.md`, `CONTRIBUTING.md`, `SECURITY.md`, `LICENSE`,
  `pyproject.toml`, dev requirements, pre-commit hooks, coverage gate, and a
  Python 3.12/3.13 CI matrix.

### Changed

- Docker image runs as an unprivileged user on
  `python:3.12-slim-bookworm`.
- Runtime dependency ranges now have upper bounds.
- CI runs lint, type checking, tests with a coverage gate, offline evaluations,
  and a container build.

### Fixed

- Deterministic checks no longer count cancelled/closed orders as open demand.
- Action proposals with identical parameters no longer collide on ID.
- Operator notes on action decisions are persisted instead of being dropped.
- HITL no longer auto-clears reports with missing confidence or ungrounded
  citations.
- The dataset generator honors small token targets and the requested scenario
  count, and accepts a configurable as-of date.
- Non-ISO dates are rejected at the schema boundary instead of silently
  breaking lexicographic comparisons.
- Forwarded requests can no longer inherit the loopback auth/rate-limit
  exemption, and cookie-authenticated state changes require a same-origin
  `Origin` header.
- Corrupt-store quarantine re-validates the file under a lock, so it cannot
  move a store another process just repaired.
- HITL treats string-valued gaps and missing/malformed hop counts as review
  triggers instead of clearing them.
- Rate-limiter key growth is pruned, and the seed sweep is capped and
  de-duplicated.
- Stage 1 evaluation now reports per-scenario linkage and mean scenario recall
  instead of relying only on aggregate ID matching.

## [2.0.0]

- Three-stage console: detached single-pass discovery, bounded LangGraph
  verification, and conditional HITL gate.
- Offline deterministic backend, synthetic dataset generator, evaluation
  harness, JSON stores, console UI, Dockerfile, and CI.
