# MirrorLab 0.9.3: Third Field-Readiness Audit and Remediation Tracker

Audit date: 2026-12-22. Auditor: Claude (Sonnet 5.5). Branch `audit-fixes`, HEAD `debe5a8` plus an uncommitted working tree
(6 modified, 4 untracked files). Follows `2026-12-16-GINGER_AUDIT-Claude.md` (G-) and `2026-12-20-GINGER_AUDIT-Claude.md` (N-).
This file uses the prefix **R-**. No code was changed by this audit; the only file written is this tracker.

## 1. Scope, method and limits

**Read in this pass:** the uncommitted diff (`MirrorLab.py` +101, `index.html` +392: history viewer, run-file and source routes,
frame viewer), the Python bodies of B2, B4, B6, B7, B8, B10, B11, B12, and the B6 / manifest / composite section of `execute_job`.

**Not read in this pass:** B1 internals, B3, B5, B9, `estimate_ghost`, `decode_media_frames`, `gpu/`, and most of the 12.8k-line
page (import modal, comparator, report, `CV_WORKER_SOURCE`). Their status rests on the passing tests and the two earlier audits.
Neither source file has been read line by line by any audit so far. **This is not a proof of correctness.**

**Evidence tags:** [R] reproduced by running code. [C] confirmed by reading code. [S] suspected, reproduce first.
**Severity:** P0 wrong or altered evidence, data loss, dead tool. P1 forensic validity, provenance, or a job the user cannot
control. P2 functional bug or robustness. P3 polish and performance.

## 2. What was executed

| Check | Result |
|---|---|
| `python -m py_compile MirrorLab.py` | passes |
| `node --check` on the extracted page script | passes |
| `node --test --test-timeout=300000 tests/js/` | **314 of 314 pass** |
| `OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q -p no:cacheprovider` | runs to 100%, no `F` / `E` in the output (the quiet flags suppressed the summary line, so no count) |
| Server running at audit start | none |
| Host disk | 32 GB free of 936 GB (97% used); `runs/` holds 2.2 GB in 10 runs |

**Still not executed anywhere:** WebGPU, live capture, a touch device, RAFT, Retinexformer, WindowSeat weights, any real footage.
B8 and B9 thresholds were tuned on synthetic clips only.

## 3. Summary

| ID | Sev | Ev | Title | Status |
|---|---|---|---|---|
| R-01 | P1 | C | History viewer prints times as `index / fps`, and `video_info` reports OpenCV's fps (a demuxer default for VFR and raw MJPEG) | **Fixed** 2026-12-22 |
| R-02 | P1 | C | `run_b6_uncertainty` returns a measured `0.0` when an input image cannot be read (the G-05 false zero, still reachable) | **Fixed** 2026-12-22 |
| R-03 | P1 | C | B2 divergence map is min-max normalised per run: noise-only clips are stretched into a convincing map; no absolute metric | **Fixed** 2026-12-22 |
| R-04 | P2 | C | B4 blends a clip-wide median into every frame (40%) and sharpens; a moving reflection can be attenuated; the method is not stated in the artifact | **Method note added** 2026-12-23; weights unchanged, parameter and tier are your decision |
| R-05 | P2 | C | B10 amplifies noise as readily as motion; the metric has no noise-floor reference | **Fixed** 2026-12-23 |
| R-06 | P2 | C | History viewer decodes server frames at 960 px wide and does not say so; with a token it buffers whole source files in RAM | **Fixed** 2026-12-23 |
| R-07 | P1 | C | The viewer rework is uncommitted again and nothing has ever been pushed off the device (disk at 97%) | **Closed 2026-12-24:** committed and pushed; pull request #1 |
| R-08 | P2 | S | The frame cap was removed (`MAX_ANALYSIS_FRAMES = 2**31 - 1`); for raw MJPEG with no frame count the RAM gate assumes 2000 frames while decoding may go to 10000 | **Reassessed** 2026-12-23: mostly refuted, see R-08 |
| R-09 | P3 | C | B7 stretches each frame independently (flicker between frames); metrics record only mode and boost | **Disclosed** 2026-12-23 (method note; stretch unchanged) |
| R-10 | P3 | C | Docs and test ergonomics (line counts, stale plan status column, 10+ minute full pytest run with no slow marker) | **Fixed** 2026-12-23 |

Carried over unchanged: N-16 (one unexplained B1 video hash), G-17 (plan tasks T15, T19, T20, T22 to T39 never verified),
the `b1_lambda` default (needs your decision), ed25519 seal (needs your decision), browser engine with thousands of frames,
tab memory 585 MB against a 400 MB target.

## 4. Tasks

### R-01 (P1 [C]): History viewer shows invented times
**Where:** `index.html` `hvFrameViewer` label: `(n / info.fps).toFixed(2) s`. `VideoFrameServer` (`MirrorLab.py` about 2361 to 2411) returns
`fps` from `cap.get(cv2.CAP_PROP_FPS)` and no per-frame timestamps.
**Problem:** CLAUDE.md states that times for variable-frame-rate sources come from file timestamps (`_variable_rate_timestamps`) and that
a time is never `index / fps` in Python, and that OpenCV's 25 fps for raw MJPEG is a demuxer default, not file metadata. The new viewer
does both. An examiner reading "frame 412, 16.48 s" off a VFR phone clip or a `.mjpg` file gets a time the file does not contain.
**Fix:** `video_info` returns `timing_basis` (`pts`, `container_fps`, `unknown`) and, for `pts`, a `times` array (or a route
`/video_frame_time`); the page prints "frame n / N" only, adding a time when the basis is `pts` or `container`, and says "time not
recorded in file" otherwise. Reuse `_variable_rate_timestamps`.
**Test:** VFR clip fixture from `tests/test_variable_frame_rate.py`: `video_info` carries `timing_basis: "pts"`; a raw MJPEG gives
`unknown` and the page label has no seconds.
- [x] Backend fields. [x] Page label. [x] Tests. [x] CHANGELOG.

### R-02 (P1 [C]): False `0.0` from B6 when an image cannot be read
**Where:** `run_b6_uncertainty`: `if ref_bgr is None or cand_bgr is None: return [], 0.0, []`. `execute_job` guards exceptions with
`guarded(..., ([], None, []), ...)` but this path does not raise, so `hallucination_ratio = 0.0` is written to
`manifest.metrics.unverified_edge_fraction` with no artifact behind it.
**Problem:** this is exactly the defect G-05 closed for "B6 did not run". A damaged or missing reference PNG reads as "no unverified
edges found".
**Fix:** return `None` in the first slot (`return [], None, []`); in `execute_job` add a `branch_errors` entry when B6 was requested
and produced no artifact.
**Test:** point B6 at a non-image file; assert `metrics["unverified_edge_fraction"] is None` and `branch_errors` names B6.
- [x] Fix. [x] Branch error. [x] Test.

### R-03 (P1 [C]): B2 divergence map cannot show "nothing here"
**Where:** `run_b2_optical_flow`: `cv2.normalize(div_accum / n, None, 0, 255, NORM_MINMAX)` then `* gain * 0.7`, colour-mapped.
**Problem:** whatever the flow field is, even Farneback noise on a static, perfectly flat scene, is rescaled to the full 0 to 255 range.
The flow video has a smoothed global scale (good), but the still that goes into reports and the contact sheet has no absolute
reference, and the artifact `metrics` carry no flow magnitude at all. A viewer sees structure either way. This is a false-positive
generator in a tool whose output is read as evidence.
**Fix:** normalise against a fixed physical scale (pixels of divergence per pair), write `max`, `p99` and `mean` of the divergence and
of the flow magnitude into `metrics`, and when p99 is below the Farneback noise floor measured on the same clip (flow between a
frame and a copy of itself with the clip's own noise level) stamp the image "below noise floor". Mirror in the browser engine (parity
note in `BRANCH_METHODS_*`).
**Test:** static clip with noise: output carries the below-floor marker; moving-plane clip: it does not, and the metrics scale with the
imposed motion.
- [x] Python. [x] Browser engine (page-level `computeOpticalFlowDivergence`). [x] Metrics. [x] Tests. Done differently from the plan: a fixed display scale plus a contrast flag, not a self-measured noise floor; thresholds are calibrated on synthetic clips only, and the flag can also fire on a strongly noisy clip with weak motion.

### R-04 (P2 [C]): B4 blends a clip-wide median into every frame
**Where:** `run_b4_multiframe_sr`: `fused_bg` is the median over up to 45 frames spread across the whole clip; each output frame is
`0.60 * local_median + 0.40 * fused_bg`, then upscaled, bilateral-filtered and unsharp-masked.
**Problem:** anything that exists in fewer than half of the sampled frames (a person walking through a reflection, a moving light) is
pulled toward the background in every frame, so B4 can weaken the very reflection an examiner is looking for; the unsharp mask adds
edge contrast that is not in the source. The branch is tiered FORENSIC and the title says "Temporal Restoration"; `metrics` hold only
`compute` and `reproducible`. The method is documented in a code comment and `CLAUDE.md`, not in the artifact.
**Fix:** put the recipe (weights, window, number of background samples, sharpen amount, "pixels are not recovered detail") into
`metrics.method_note` in both engines, and make the background weight a parameter (default unchanged, so forensic results do not
move without your decision). Consider moving B4 to tier `ENHANCEMENT`.
- [x] Method note (both engines). [ ] Parameter `b4_bg_weight` (range-checked): deferred, changes forensic results. [ ] Tier decision (yours).

### R-05 (P2 [C]): B10 amplifies noise and signal alike
**Where:** `run_b10_temporal_amp`: gain 2 to 20, `tanh` soft limit; metric `mean_temporal_energy` only.
**Problem:** with gain 20 sensor noise and H.264 flicker become visible "micro-motion". Nothing records how much of the energy is
noise, so two clips cannot be compared and a quiet clip looks active.
**Fix:** measure the energy of a high-frequency reference (the `high` band on a region or the whole frame) and record
`noise_floor_energy` and `energy_over_floor`; note in `metrics` that gain is applied to noise too.
- [x] Metric (`frame_difference_reference`, an upper bound, not a measured noise floor). [x] Note. [x] Both engines. [x] Test.

### R-06 (P2 [C]): History viewer: unstated downscale and buffering
**Where:** `hvFrameViewer` requests `video_frame?...&w=960`; `hvAssetUrl` calls `fetchProtectedAssetBlobUrl` for every image and video.
**Problem:** (a) the examiner looks at a 960 px frame without being told; zoom judgements on a 1080p or 4K source are made on a
resampled image. (b) with `--api-token` a video tile downloads the whole file into a blob (a source can be 2 GB). The code defers
this to "on request", which is the right call, but there is no size warning before it.
**Fix:** label "decoded at 960 px, not the original pixels" with a "full size" link (`w=0` or native); before a token fetch show the
size from `/api/runs/{id}/files` and confirm above a threshold (for example 200 MB).
- [x] Label and Larger option (capped at 2560 px by the route). [x] Size confirmation (200 MB). [x] Test.

### R-07 (P1 [C]): Work exists only on this phone
`git status`: `CHANGELOG.md`, `CLAUDE.md`, `MirrorLab.py`, `index.html`, `tests/test_estimate_bytes.py`, `tests/test_video_frames.py` modified;
`tests/js/header_collapse.test.mjs`, `tests/js/history_viewer.test.mjs`, `tests/test_history_viewer.py` untracked. The last push was
`07f3c04`; six later commits exist only locally.
- [ ] You decide: commit the viewer work (suites are green: 314 JS tests, pytest clean) and push to a remote.

### R-08 (P2 [S]): Removed frame cap and the RAM gate on unknown-length streams
**Where:** `MAX_ANALYSIS_FRAMES = 2**31 - 1` (`MirrorLab.py:241`), `UNKNOWN_CLIP_FRAMES = 2000`, `MAX_UNREPORTED_STREAM_FRAMES = 10000`,
`estimate_decode_bytes`.
**Problem:** the Pydantic bound `le=MAX_ANALYSIS_FRAMES` no longer validates anything. For a raw MJPEG with no index the estimate uses
2000 frames (after a probe attempt) while the decode loop is allowed up to 10000, so the gate can understate memory five-fold. The
decoder records a disclosure when it hits the 10000 cap, which is correct, but the refusal comes after the allocation, not before.
**Reassessment 2026-12-23 (read, not run):** `_probe_dims_fallback` does not assume 2000 frames for a raw MJPEG. It decodes the first JPEG, takes the mean size of the first 64 slices and extrapolates `file size / mean slice size`, so the gate sees a count proportional to the file. 2000 applies only when that probe fails outright (width or height 0). What remains: (a) the extrapolation is wrong when slice sizes vary a lot along the file (a still scene followed by a busy one), so the gate can be off by some factor in either direction; (b) the request-model bound `le=MAX_ANALYSIS_FRAMES` validates nothing. Neither is shown to cause a failure. A 6000-frame reproduction on this phone would take minutes of decode and disk, so it was not run.
**Original suspicion, kept for the record:** a 6000-frame raw MJPEG at 1080p; compare the gate's estimate with `MemoryMonitor` peak.
**Fix (if confirmed):** have `_probe_dims_fallback` count frames by scanning for JPEG markers (cheap, streaming), or make the gate treat
unknown length as `MAX_UNREPORTED_STREAM_FRAMES`. Give request models a sane upper bound again (for example 1,000,000).
- [ ] Reproduce. [ ] Fix. [ ] Test.

### R-09 (P3 [C]): B7 per-frame stretch
`_spectral_chroma_frame` is applied per frame, so statistics (and therefore colours) can change between frames. Record the per-frame
scale factors or use clip-level statistics. Metrics add `stretch: per_frame|clip`.
- [x] Method note in both engines. [ ] Clip-level statistics: not done, it would change B7 output (your decision).

### R-10 (P3 [C]): Documentation and test ergonomics
- `CLAUDE.md` says `index.html` about 12.4k lines and `MirrorLab.py` about 9.1k; both are now 12.9k and 9.3k.
- The 2026-12-14 plan's status column is still all `[ ]` (G-16, N-13).
- The full pytest run takes over 10 minutes on this device and `-q` hides the count; add a `slow` marker, a `tests/README.md` line for the
  quick subset, and use `-q` without the second `-q`.
- [x] Line counts and README note. [x] `slow` marker added 2026-12-23 on the three Node-vs-Python ghost tests (the rest of the run is a long tail under 6 s each). The 2026-12-14 plan has no status column to update; that part of the finding was mistaken.

## 4a. Real-footage validation (2026-12-23)

First test on real footage, using the public S2R-Bench dataset (method and scripts in `docs/validation/`). Six 4K clips of a hand-held camera
filmed through glass, each with a ground-truth reflection-free video.

| ID | Sev | Ev | Finding | Status |
|---|---|---|---|---|
| V-01 | P1 | R | B1 uses frames it could not register, unaligned, without a warning (ORB registered 8 of 47 frames on `DSC_0006`; `warnings` was empty, `separation_meaningful` true) | **Fixed** 2026-12-23: `registration_fraction`, `unregistered_frame_indices`, `unregistered_displaced_*`, and a manifest warning when more than 10% of frames failed to register and are displaced from the reference (a static camera, a flat window or a small moving overlay stays quiet: an earlier version warned on those and was narrowed). Re-run on the real clip: warning names frames 9 to 47. Outputs are unchanged (the frames are still used, now disclosed). Tests: `tests/test_audit_r.py` |
| V-02 | P2 | C | The browser engine's stabiliser only searches ±10 px of translation (no homography); a moving camera is silently out of range | **Fixed** 2026-12-23: `frames_at_search_bound` in the `raw_baseline` alignment metrics and a warning when more than 10% of frames sit on the edge of the window. Tests: `tests/js/b1_search_bound.test.mjs`, `tests/js/b2_flow.test.mjs` |
| V-03 | P2 | R | These clips cannot validate reflection removal: the camera moves through a scene with depth, and the reflection is very weak (raw frame vs ground truth ZNCC 0.997) | Limitation of the dataset, not a defect. A useful test set needs a fixed camera and glass with a strong reflection, with a ground-truth transmission frame |
| V-04 | info | R | B8 automatic detection on 12 real clips: no usable offset in 11, one ambiguous candidate that writes no output; no false confident detection | Negative control only; no clip had a real ghost, so the true-positive side of B8 and all of B9 are still unvalidated on real footage |
| V-05 | P2 | R | B8 automatic detection has no recall on real photos: 0 of 59 real glass-ghost mixtures (SIR2 Postcard, 3/5/10 mm) got an offset, and the ghost-free backgrounds got the same verdicts, so the estimator follows scene structure. 10 mm (about 44 px) is also beyond the auto ring (5% of the width, about 27 px here) | Documented, thresholds **not** changed (see below) |
| V-06 | info | R | B8 deconvolution with the true offset removes a real ghost: the lag-d autocorrelation peak fell in 19 of 19 real reflection-only images (mean 0.43 to 0.11); the working sign differs per sequence, so the direction ambiguity the tool reports is real | Positive result; filter validated on real glass for the whole-frame-ghost model |
| V-07 | P2 | C | B8's model is a whole-frame shifted copy. On real glass only the reflection layer is ghosted, so on a mixture the model does not hold for the transmitted scene | **Disclosed** 2026-12-23: `method_note` on the B8 artifact in both engines |
| V-08 | P2 | R | The B8 auto ring grew with the width of the analysed crop (at most 640 px), so it never exceeded 32 px: a 40 px ghost on a 720p or 1080p clip could not be found, against the documented limit of 48 px (and the docstring says "1080p") | **Fixed** 2026-12-23 in both engines: the ring is sized from the frame width. A known 40 px ghost on 1280x720 is found (Python and JS tests); all hostile no-ghost scenes, 59 ghost-free photos and the 12 real clips still give no detection |
| V-09 | P2 | R | On reflection-only images the estimator often finds the right peak and then rejects it at the sparsity gate: 12 of 19 at 3 mm found (-14, 0), the independent estimate, and failed with deconvolution 3 to 8% less sparse (limit 2%), probably noise amplification | Not changed. A control-lag comparison does not separate real ghosts from false peaks on this data (candidate-minus-control gap +0.6% at 3 mm, about 0 at 5 mm, -1.3% for false peaks), so any new gate would be tuned on noise. The rejected candidate is already in the manifest's `branch_skips` (dx, dy, ratios) |
| V-10 | info | R | Detecting the ghost on the reflection layer only (frame minus a 10th-percentile envelope) was tested on composites of a static real background plus a moving, really ghosted reflection: 1 of 24 correct offsets against 0 of 24 on the raw frames; no false detections in 10 ghost-free composites | Negative result: not worth a new mode with the current estimator |
| V-11 | info | R | No public dataset with a fixed camera, real glass and a ground-truth video was found. S2R-Bench: all 60 clips have camera motion (at least 83 px at 480 wide); SIR2 is still images; DRR images only; EvReflection real data is event-camera `.h5` on Google Drive | `docs/validation/FIELD_CAPTURE_PROTOCOL.md` describes how to record a set with your own equipment; B9 and B8's automatic mode on video need it |

**Why B8's thresholds were not loosened (V-05).** The gates that reject periodic and competing peaks were added to stop false detections on edge, lattice
and periodic scenes (commits `5470872`, `5db70a9`); loosening them on 59 postcard photos of one lab setup would trade that protection for recall
on a single kind of image. What was done instead: the evidence is recorded, the existing caveat ("no evidence is not the same as no ghost") stands,
and the manual offset path (sliders up to 48 px, validated in V-06) is the way to use B8 on real glass. Open follow-ups, each needing your call:
the three follow-ups were taken on 2026-12-23: (a) the ring (V-08, fixed: it was sized from the crop, not the frame), (b) the reflection layer
(V-10, tried, no gain), (c) a fixed-camera video set (V-11, none exists publicly; capture protocol written). What remains is (c): record the set.

Also observed on `DSC_0006`: B1 median and mean of a panning clip look plausible at a glance (banded chairs, smeared curtain) but are wrong. The new
warning is the only thing that tells an examiner so; any future "separation meaningful" claim should depend on registration as well.

## 4b. G-17 verification pass over the 2026-12-14 plan (started 2026-12-23)

Method: each task's named identifiers and behaviour were looked up in the current code. "Present" below means the code does what the task asked, judged by reading the named function; it is not a measurement.

| Task | Result |
|---|---|
| T24 browser resolution | **Was open, now disclosed.** The 440x340 cap stays (it protects memory and speed, and raising it would move every browser output and golden hash). The manifest now carries `analysis_resolution` (analysis size, window size in the loaded frames, scale, cap, note that `analysis_res` is Python-only). |
| T30 engine switch | **Two defects were open, now fixed.** Switching engines no longer re-uploads (so the ROI is not replaced). A Python run with no source no longer falls through to the browser engine on demo frames; it stops with a message. A browser run on the server's lossy preview frames (`state.framesServerPreview`) is refused, because it would have been attributed to the original file's SHA-256. |
| T35 WebGPU | Present: buffer-limit checks, parity self-test, CPU fallback, `gpu_mode`. **Added:** `out-of-memory` and `validation` error scopes around the B4 GPU run; an error now throws and the CPU path runs, where before a queue error could read back zeros as a result. Not tested against a real or mock device (no GPU here); the test pins the source. |
| T38 RAM gate for raw MJPEG | **Was open, now fixed.** `jpegDimensions` reads the first slice's SOF marker; both raw-MJPEG probes set `nativeW/H` instead of 0, so the gate no longer assumes 640x480. |
| T26 B10 bands, T27 B4 background, T28 flicker/MSR, T29 labels, T32 B5 cap, T33 executor and 429 | Present in code (`b10_ema_alpha` with Hz constants, `b4` noise-gated blend, MSR naming, `BRANCH_METHODS_*`, `b5_max_frames`, `ThreadPoolExecutor` and a 429). Their tests exist for B10 (`test_b10_fps.py`); the others were not re-run against the plan's exact test text. |
| T25 B2 | Done in R-03 (fixed scale, statistics, low-signal flag). The plan's `px_per_second` field is not present. |
| T23 registration | Sharpness is recorded per frame and unregistered indices are reported (V-01). Whether the reference is chosen as the sharpest of the first 30 was not confirmed. |
| T22 browser stabiliser | `atBound` added (V-02). The plan's `reliable` flag, sub-pixel fit and pyramid are **not** present. Decision 2026-12-23: kept as a documented limit with a warning; a pyramid would change browser output and there is no real footage to validate it. Revisit if a field clip shows the browser engine failing inside +-10 px. |
| T20 B6 naming | **Fixed 2026-12-23:** titles now read "B6 · Edge Disagreement, heuristic" in both engines and the page label. The reference-frame and per-candidate parts of the task were not re-checked. |
| T34 uncancellable waits | **GPU helper fixed 2026-12-23:** `_read_exact` now waits with `select` and a deadline (`MIRRORLAB_GPU_TIMEOUT`, default 60 s per silent gap), kills the helper and raises, and B4's existing handler continues on the CPU. The ffmpeg frame reader gets a watchdog timer that kills a stalled ffmpeg at its 180 s deadline (before, the deadline was only tested after a frame arrived). Tests cover the helper; the watchdog is not tested (its deadline is fixed at 180 s). Cancel-during-upload in the page: not checked. |
| T37 contact sheet | **Fixed 2026-12-24:** both engines print a header band on the sheet (version and engine, run and job id for Python, source name and SHA-256, UTC time, range, frame count; the browser marks a preview run). The plan's case-number and examiner fields were not added: they need a place to enter them and a decision on what goes in the sealed manifest. |
| T36 UI state | **Partly fixed 2026-12-24:** the profile import already checked the ROI and clamped numbers; it now also refuses a dropdown value that is not one of the control's options (it used to blank the control) and names what it ignored. The I and O trim shortcuts now work only on the Stage tab. Not touched: typing in the API URL dropping the run id, and the histogram not following trim. |
| T19 pre-analysis | **Partly fixed 2026-12-24:** `analysis.roi_source` (`detected`, `default_inset`, `user_override`) is returned, and the page warns when the ROI is the default inset. Not checked: the browser motion profile for identical frames, and blockiness measured on the source ROI. |
| T15 frame range | **Fixed 2026-12-24:** the Frame Range import used the target rate to turn source frame numbers into seconds; it now uses the source rate. |
| T19 rest | **Fixed 2026-12-24:** the browser motion label (still, noisy-still, unknown) and blockiness as an on-grid / off-grid ratio on the unwarped decoded frame in both engines. |
| T36 rest | **Fixed 2026-12-24:** the API URL no longer drops the run id while typing. The histogram and pre-analysis already follow trim changes (`scheduleBrowserPreAnalysis` runs from every trim handler); only playback position is not followed, and that is left. |
| T39 benchmarks | **Done 2026-12-24:** `tests/bench.py` and `tests/js/bench.mjs`, baseline table in the CHANGELOG. The plan's hot-path optimisations (cache the B8 filter, histogram percentiles, and so on) were not done: nothing measured says they matter, and the plan said to change only what the measurement supports. |

## 5. Ordered work plan

1. **Protect the work:** R-07 (needs your decision on commit and push).
2. **Stop false or invented values:** R-02, R-01, R-03 (all small, all P1).
3. **Say what the enhancements do:** R-04, R-05, R-09, then R-06.
4. **Check the gate:** R-08 (reproduce first).
5. **Housekeeping:** R-10.
6. Then the carry-over list: real-footage validation of B8 and B9, an Android Chrome run-through including WebGPU, the model branches, the
   `b1_lambda` and signature decisions, and a known-answer end-to-end test sealed and verified by an independent tool.

## 5a. Decisions taken for you (2026-12-23)

You asked for sensible decisions. The rule used: nothing that changes forensic output goes in without real footage to justify it, and every
enhancement says what it does. Each can be reversed by asking.

| Question | Decision | Reason |
|---|---|---|
| `b4_bg_weight` parameter | **Not added.** B4 keeps 0.60 local + 0.40 clip-wide background. | The weights are shared by the Python path, the browser CPU path and the WebGPU shader, and the engines are parity-tested within 3/255. A parameter in one engine would break that, and a page control needs range checks in both. The method note already tells the examiner to compare with the raw frames. Revisit if a real case shows a reflection lost in B4. |
| B4 tier | **Stays FORENSIC**, with the method note. | The tier drives the UI, contact sheet and report grouping; moving it without a design for the "enhancement" group would hide B4 rather than explain it. |
| B7 clip-level statistics | **Keep per-frame `dstretch`**, as disclosed. | Per-frame statistics are the usual DStretch convention. Clip-level would change every B7 video and the golden baselines for no evidenced gain. |
| `b1_lambda` default | **Keep the current default.** | It changes B1 results; a better value can only be chosen against real footage with known ground truth, which does not exist here yet. |
| Seal: HMAC or ed25519 | **Keep HMAC** (`MIRRORLAB_SEAL_KEY`). Add ed25519 only when a third party who must not hold the secret needs to verify. | Public-key signing needs a key-distribution decision that depends on who your examiners and reviewers are. Until then, write the logged `manifest_sha256` into the case notes; that covers a rewritten archive. |

What still cannot be decided from here: validating the B8 (true positives) and B9 thresholds on real footage with a fixed camera and a strong reflection, and an Android Chrome and WebGPU run-through.

## 6. Verification checklist for every change

```
python -m py_compile MirrorLab.py
# extract the page script, then: node --check page.js
node --test --test-timeout=300000 tests/js/
OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -p no:cacheprovider
sh tailwind/rebuild.sh        # after adding utility classes
```
Run the determinism check (same job twice, compare `sha256` / `video_sha256`) after any change to a branch, the scheduler or the encoder.
Update `CHANGELOG.md` and keep `APP_VERSION` in sync. Do not run the full suites while a user job is active on the same device.
