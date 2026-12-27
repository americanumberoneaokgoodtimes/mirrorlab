# MirrorLab: architecture and quality task tracker

Date: 2026-12-27. Sources: a Gortex architecture review and quality audit of the working tree on `main`, including uncommitted changes, plus problems found while fixing them.

**Status: all tasks done, not committed.** Final run: 408 Python and 355 JavaScript tests pass (baseline 375 and 348). Python line coverage of `MirrorLab.py` is 85%.

## Fixed

### P0: the unreleased UI changes were broken

The baseline suites passed with both of these present, because no test reached them.

- [x] **Every `addLog` call threw** `ReferenceError: viewer is not defined`. Found by an undeclared-name lint pass. Test: `tests/js/log_viewer.test.mjs`.
- [x] **T1. "Set A" in the workspace list threw** `idx is not defined`. The button is removed there; the one on result cards is unaffected. Test: `tests/js/workspace_manager.test.mjs` clicks every row button.
- [x] ESLint `no-undef` over the page script and the worker: no findings.

### P1

- [x] **T2. Comparison video silently skipped.** B12 is now compared. When nothing comparable exists (B6 or B11 alone), `branch_skips` says why, in both engines. Tests: `tests/test_composite_video.py`, `tests/js/composite_choice.test.mjs`.

### P2

- [x] **T3. Parity test** for the branch lists, method tables, profile import and comparison order: `tests/test_branch_parity.py`.
- [x] **B6, B7, B9 and B10 had no method description** in either engine (found by T3). Added. Golden worker hashes re-recorded; only the `metrics` hash of those four outputs changed.
- [x] **T4. Request validators** are in one base class. `/api/run` range errors now use the same wording as the other routes. Test: `tests/test_request_validators.py`.
- [x] **T5. Unreachable B4 fallback** removed.
- [x] **API docs were readable without the token** (`/docs`, `/redoc`, `/openapi.json`).
- [x] **Artifact route matched internal folder names case-sensitively**, which matters on case-insensitive filesystems.
- [x] **Run ids with a trailing newline were accepted.** Tests for these three: `tests/test_access_hardening.py`.
- [x] **Refused result videos were dropped without a log line** (remainder of G-12 from `docs/2026-12-16-GINGER_AUDIT-Claude.md`). Test: `tests/js/result_fetch.test.mjs`.

### P3: structure

- [x] **T6. Branch table** (`StabilisedBranch`, `COMPARISON_PRIORITY`) for B2 and B7 to B12. Across five job sets, 62 artifact hashes, order, skips, warnings and stages matched the old code.
- [x] **T7. Browser engine visible to code analysis.** It moved into `<template id="cv-worker-template">`, with identical bytes. Its functions now show up in symbol search. Checked in headless Chromium from a file and from the server.
- [x] **T8. Large functions split.** Manifest assembly left `execute_job`; `decode_media_frames` is one function per decoder; B1 is alignment, separation/output and artifact listing. Identical results across 91 decode cases and seven B1 modes.
  - One deliberate difference in a fallback-only path: if OpenCV delivers nothing for a variable-rate file, the other decoders now receive the requested times instead of frame numbers derived from OpenCV's timestamps.
- [x] **T9. Community table** in `AGENTS.md` replaced by the query that lists current IDs.

### T10. Gaps

- [x] Baseline recorded before changes.
- [x] Coverage measured for Python. **The browser code is not measured**: the test harness evaluates it in a `vm` context that the coverage report does not include.
- [x] Token check, path confinement and middleware reviewed; findings fixed above.
- [x] Engine parity: B4 claimed to match but had no test; `tests/test_b4_parity.py` confirms it within 3/255. B8 and B9 have live comparisons, B11 and B12 shared fixtures. B6, B7 and B10 are not claimed to match and were not compared.

## Needs a decision (not changed)

- [ ] **Commit and push.** Everything, including the earlier unreleased audit work, exists only in this working tree.
- [ ] **Run manifest with several jobs** (G-14). `runs/<id>/manifest.json` describes the latest job only; each job keeps its own. Turning it into an index would change the evidence format and bundle verification.
- [ ] **Old checkboxes.** The trackers in `docs/` still show open boxes for work that appears done. A spot check found the features and, for several, tests; not every item was verified.
