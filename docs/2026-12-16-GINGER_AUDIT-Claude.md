# MirrorLab 0.9.3: Field-Readiness Audit and Remediation Tracker

Audit date: 2026-12-16. Auditor: Claude (Sonnet 5.5). Branch `audit-fixes`, base commit `9b2000a`.
Companion to `docs/superpowers/plans/2026-12-14-mirrorlab-forensic-audit.md` (the 39-task plan of 2026-12-14).
That plan's status column is stale (every row still shows `[ ]`); section 3 records the real state.

## 1. Scope, method and limits

**Read in full or in the relevant part:** `execute_job`, `run_b1_homography_rpca`, `decode_media_frames`,
`_select_frame_indices`, every `/api/*` handler, the security middleware, run-directory safety, quota,
integrity helpers, `main()`, the frontend run orchestration (`runSelectedBranches`,
`runPipelineOnPythonBackend`, `collectSelectedBranchesAndParams`), the export/bundle functions and the
`CV_WORKER_SOURCE` B1 section. B2 to B10 internals, `gpu/` and the remainder of the worker were **not**
re-read in this pass; their findings come from the 2026-12-14 plan and the recent commits.

**Executed:**

| Check | Result |
|---|---|
| `python -m py_compile MirrorLab.py` | passes |
| `node --check` on the page script at `9b2000a` | **fails**: see G-01 |
| `node --test tests/js/` at `9b2000a` + local B1 tests | 124 of 126 fail or error behind G-01 |
| `node --test tests/js/` after the G-01 and G-02 fixes | **126 of 126 pass** |
| `/usr/bin/python -m pytest tests -q` | **all pass** (the interpreter with the dependencies) |

**Not executed (still unverified):** a real browser (import, MediaRecorder, canvas UI), WebGPU, the Vulkan helper,
RAFT, Retinexformer, WindowSeat weights, any real footage. Detector thresholds (B8, B9) were tuned on synthetic
clips only. Nothing here proves the tool is "100% correct"; section 6 lists what would.

**Evidence tags:** [R] reproduced by running code. [C] confirmed by reading code. [S] suspected, reproduce first.
**Severity:** P0 wrong or altered evidence, false finding, data loss, dead tool. P1 forensic validity or provenance.
P2 functional bug or robustness. P3 polish and performance.

## 2. Summary

| ID | Sev | Ev | Title | Status |
|---|---|---|---|---|
| G-01 | P0 | R | Committed `index.html` does not parse: the whole UI is dead | **Fixed** (uncommitted) |
| G-02 | P3 | R | `b1_rpca.test.mjs` expects an impossible value (6.75) | **Fixed** (uncommitted) |
| G-03 | P2 | C | B1 tests are untracked; the commit message claims a state the tests never validated | Open |
| G-04 | P1 | C | One failing branch discards the whole job (only B5 is isolated) | **Fixed** (uncommitted) |
| G-05 | P1 | C | `unverified_edge_fraction` is a false `0.0` when B6 did not run | **Fixed** (uncommitted) |
| G-06 | P1 | C | Non-loopback bind without `--api-token` only logs a warning | **Fixed** (uncommitted) |
| G-07 | P2 | C | Completed jobs cannot be rediscovered after a restart or reload | Covered: workspace "Load" restores the latest results; `_job_from_disk` recovers a job id |
| G-08 | P2 | C | A failed analysis deletes the uploaded evidence without a log entry | **Fixed** 2026-12-19 |
| G-09 | P1 | C | Timestamps assume constant frame rate (VFR footage) | **Fixed** 2026-12-19 (Python; the browser already used media timestamps) |
| G-10 | P1 | C | Browser engine: videos are never hashed; the "bundle" is a PNG checksum list | **Fixed** 2026-12-19 (ZIP with manifest, checksums, PNGs; videos hashed when exported) |
| G-11 | P1 | C | WebM export clamps output to 5..30 fps: faster clips are silently re-timed | **Fixed** 2026-12-19 |
| G-12 | P2 | C | Python-mode result loading swallows image and video errors | **Fixed** 2026-12-19 |
| G-13 | P2 | C | Exports leave no provenance record | **Fixed** 2026-12-19 |
| G-14 | P2 | C | Concurrent jobs on one run overwrite the run manifest | By design: run manifest = latest job; all job manifests kept and bundled with scope=all |
| G-15 | P2 | S | Colour matrix, rotation and bit depth of the decode are not recorded | **Fixed** 2026-12-19 (recorded) |
| G-16 | P3 | C | `tests/README.md` run command fails on Android; plan status column stale | Open |
| G-17 | P1 to P3 | C/S | Earlier-plan tasks not yet verified (T15, T19, T20, T22 to T39) | Open |

## 3. State of the 2026-12-14 plan (git history plus code)

| Tasks | State | Evidence |
|---|---|---|
| 1, 2, 3, 4, 5, 6 | Done | commits `559b633` to `b2798a3` |
| 10, 11, 13, 14 | Done | `d8b28cb`, `3340efa`, `846e7aa`, `70b5125` and follow-ups |
| 17 (B9), 18 (ghost) | Done, synthetic validation only | `15777a5` to `5470872` |
| 21 (B1 low-rank vs display) | Done in `9b2000a`, **UI dead until G-01** | tests pass after G-01 |
| 7 | Partly: provenance added; **false 0.0 metric remains** (G-05) | `execute_job` |
| 8 | Open (G-10) | browser manifest lists PNG hashes only |
| 9 | Open (G-13) | `api_export_window_video` writes no record |
| 12 | Open (G-09) | `decode_media_frames` uses `index / fps` |
| 16 | Open (G-11) | `recordFramesToVideoDownload` |
| 15, 19, 20, 22 to 39 | Not re-verified in this pass | see G-17 |

## 4. Tasks

### G-01 (P0 [R]): Committed `index.html` does not parse
**Where:** `index.html:2273`, a `//` comment inside the `CV_WORKER_SOURCE` template literal.
**Problem:** the comment contains a backtick pair around `darkest`. A backtick inside a template string ends it,
so the script is a syntax error and nothing on the page runs. HEAD before `9b2000a` parsed.
**Fix:** remove the backticks. Add a guard so this cannot recur: a test that fails if `CV_WORKER_SOURCE`
contains an unescaped backtick or `${` other than the intended ones (`tests/js/smoke.test.mjs`), and
`node --check` of the extracted page script in the checklist.
**Status:** fixed in the working tree; page script parses; 126 of 126 JS tests pass.
- [x] Remove the backticks.
- [x] Add the guard test (`smoke.test.mjs`: whole page script parses; template ends at the right backtick; fails on the broken HEAD).
- [ ] Commit the fix.

### G-02 (P3 [R]): Impossible expectation in the B1 residual-scale test
**Where:** `tests/js/b1_rpca.test.mjs:166`. Data are integers 0 to 6 in a quarter-level histogram: the 99th
percentile can only be bin 24 / 4 = 6, never 6.75. The code (`b1ResidualScale`) is right; the test was wrong.
- [x] Expect 6.
- [ ] Commit with G-03.

### G-03 (P2 [C]): B1 tests untracked
`tests/test_b1_rpca.py` and `tests/js/b1_rpca.test.mjs` are not in git, yet `9b2000a` rewrote B1 behaviour.
- [ ] Commit both files together with the G-01 and G-02 fixes.

### G-04 (P1 [C]): One failing branch discards the whole job
**Where:** `execute_job`. Only B5 sits in `try/except` with `branch_errors`. A failure in B2, B3, B4, B6, B7,
B8, B9, B10, the contact sheet or the comparison video propagates to the outer handler, sets `status: error`,
**writes no manifest**, and leaves B1 outputs (often hours of work) on disk, unhashed and unlisted.
**Fix:** wrap each optional branch in one helper (`run_branch(name, fn)`) that records `branch_errors`, logs,
and continues; `JobCancelledError` still propagates. B1 stays fatal (everything depends on it). A job with at
least one failed branch still ends `completed` (the page polls for exactly that status; a new status would hang
its poll loop) and reports `branch_errors` in the manifest, which the page already shows. The manifest is always
written for whatever succeeded.
**Implemented:** `guarded()` in `execute_job` around B2, B3, B4, B6, B7, B8, B9, B10, contact sheet and comparison
video (B5 keeps its own handler); `tests/test_branch_isolation.py`.
**Test:** monkeypatch `run_b9_lens_glint` to raise; assert the job completes, the manifest lists B1 and
`branch_errors` names B9, and the bundle verifies.
- [x] Implement helper. [x] Frontend needs no change (it already reads `branch_errors`). [x] Test and CHANGELOG.

### G-05 (P1 [C]): False `0.0` for `unverified_edge_fraction`
**Where:** `execute_job` (`hallucination_ratio = 0.0`, then written to `manifest.metrics`) and the frontend.
A run without B6 reports a measurement of exactly zero, which reads as "no unverified edges found".
**Fix:** `None` unless B6 ran; frontend shows "not computed"; browser manifest the same.
**Test:** run without B6 and assert `metrics["unverified_edge_fraction"] is None`; with B6 it is a float.
- [x] Backend, browser worker (`unverifiedFraction = null`), results card (`Number.isFinite`), test, CHANGELOG.

### G-06 (P1 [C]): Remote bind without a token is allowed
**Where:** `main()`: a non-loopback `--host` without `--api-token` logs a warning. In that mode the Host guard
is off, so every uploaded video, manifest and the delete route are open to the network.
**Fix:** refuse to start unless a token is set or `--insecure-no-token` is passed explicitly.
**Test:** unit test on an extracted `validate_bind(host, token, insecure)`.
- [x] `check_bind_security` + `--insecure-no-token`, `tests/test_bind.py`, README, CHANGELOG. [ ] CLAUDE.md flag list.

### G-07 (P2 [C]): Results cannot be recovered after a restart
**Where:** `JOBS` is memory only; the frontend 404 path says "Re-run the branches". The finished artifacts and
`02_jobs/<id>/manifest.json` are on disk.
**Fix:** `GET /api/runs/{run_id}/jobs` lists job ids with status derived from the on-disk manifests (registered
before the generic artifact route); the UI offers "Load previous results" for the current run.
- [ ] Endpoint and test. [ ] UI button reuses the existing result-loading code.

### G-08 (P2 [C]): Failed analysis deletes uploaded evidence silently
**Where:** `api_analyze` (`shutil.rmtree(run_dir)` on any failure). A file that fails to decode (missing codec) is
removed with no `deletions.log` line, and the SHA-256 recorded at upload disappears.
**Fix:** keep the SHA-256 and size in the error response; log the removal to `deletions.log` with reason
`analyze_failed`.
- [ ] Implement and test.

### G-09 (P1 [C]): Variable frame rate
**Where:** `decode_media_frames`: `start_f = round(start_sec * fps)`, `range_*_sec = index / fps`. On VFR phone or
DVR clips the reported times and the selected range are wrong, and the manifest states them as fact.
**Fix:** read packet timestamps with `ffprobe -show_entries packet=pts_time` when the stream is VFR (avg vs
r_frame_rate differ), use them for range selection, previews and the manifest; record `timing_basis:
"pts"|"constant_rate"`.
**Test:** ffmpeg-built VFR clip (command in the 2026-12-14 plan, Task 12).
- [ ] Python. [ ] Browser engine mirror (`detectContainerFps` stays, times come from `requestVideoFrameCallback`).

### G-10 (P1 [C]): Browser engine does not hash its videos
**Where:** `downloadSwgdeEvidenceBundle` (browser branch) writes `CHECKSUMS` lines `sha256  <id>.png` only;
the manifest says `sha256_scope: exported_png_file_bytes`. Video artifacts are unhashed, and there is no
manifest file in the export.
**Fix:** export `manifest.json`, `CHECKSUMS.sha256` covering every exported file, and hash each video as the
bytes the user downloads (or state plainly that browser videos are viewing copies).
- [ ] Implement with the exported bytes hashed at download time.

### G-11 (P1 [C]): WebM export re-times fast clips
**Where:** `recordFramesToVideoDownload`: `safeFps = clamp(wantFps, 5, 30)`. A 60 or 240 fps result plays at 30
fps, doubling or octupling its duration, and nothing says so.
**Fix:** when `wantFps > 30`, name the file `_slow<factor>x`, toast the factor, and write the true fps into
the sidecar record; label every MediaRecorder export "viewing copy, not evidentiary".
- [ ] Implement. [ ] Test `exportTiming(wantFps)` as a pure function.

### G-12 (P2 [C]): Silent failures when loading results in Python mode
**Where:** `runPipelineOnPythonBackend`: `catch (_) {}` around image and video fetches. With a token set and a
network hiccup the card shows a broken image and no log line.
**Fix:** log a WARN naming the artifact, mark the card "preview unavailable".
- [ ] Implement.

### G-13 (P2 [C]): Exports leave no record
`api_export_window_video` returns metadata but writes none beside the MP4. Plan Task 9 specifies
`01_exports/<name>.json` (source SHA-256, ROI, frame indices, fps and origin, flags, output SHA-256).
- [ ] Implement, include the record in `bundle.zip`.

### G-14 (P2 [C]): Concurrent jobs overwrite `runs/<id>/manifest.json`
Two jobs on one run both write the run manifest; the later wins. The bundle keeps both job manifests, but the
run manifest the UI trusts describes only one.
**Fix:** write `manifest.json` as an index of all job manifests (job id, branches, status), not a copy of the last.
- [ ] Implement with a test running two jobs.

### G-15 (P2 [S]): Decode provenance gaps
The manifest does not record the pixel format, colour matrix (BT.601 vs BT.709), range (limited/full), bit depth,
rotation tag or whether OpenCV auto-rotated. All change pixel values and orientation.
- [ ] Record `ffprobe` stream fields in `source_decode`; reproduce with a rotated clip before changing behaviour.

### G-16 (P3 [C]): Documentation drift
- `tests/README.md` gives a `uv run` command that cannot build Pillow on Android; record `/usr/bin/python -m pytest`.
- Plan status column all `[ ]`.
- [x] `tests/README.md` updated. [ ] Plan status column.

### G-17 (P1 to P3): Remaining plan tasks to verify, then fix
Verify each against current code before work: T15 (fps provenance for range), T19 (pre-analysis metrics),
T20 (edge-disagreement naming), T22 (browser stabiliser beyond 10 px), T23 to T31 (registration failures, analysis
resolution disclosure, B2/B10/B4 definitions, flicker, labels, engine switch, comparator), T32 to T39 (B5 hang,
queue starvation, uncancellable hangs, WebGPU errors, stale UI state, report sheet, MJPEG RAM gate, performance).
- [ ] One verification pass; convert each to a G-number with evidence.

## 5. Ordered work plan

1. **Make the tree sound:** G-01 (guard test), G-02, G-03: commit. Nothing else is meaningful while the page is dead.
2. **Never lose or mislabel work:** G-04, G-05, G-14.
3. **Close the open door:** G-06, then G-08.
4. **Recover and record:** G-07, G-13, G-12.
5. **Timing truth:** G-09, G-11.
6. **Browser evidence parity:** G-10.
7. **Provenance depth:** G-15, then G-17.

## 6. What "complete and correct" would still require

- Real-footage validation of B8 and B9 thresholds (all tuning so far is synthetic).
- A run of the page in a real browser (Android Chrome): import, WebGPU self-test, MediaRecorder, UI flows.
- GPU helper and model branches (RAFT, Retinexformer, WindowSeat) exercised on the target device.
- A known-answer end-to-end test: an evidence clip with a documented ground truth, sealed, bundled and verified
  by an independent tool.

## 7. Verification checklist for every change

```
python -m py_compile MirrorLab.py
python - <<'E'   # extract the page script, then
node --check page.js
E
node --test tests/js/
OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q
sh tailwind/rebuild.sh    # after adding utility classes
```
Update `CHANGELOG.md` for every change; keep `APP_VERSION` in sync.
