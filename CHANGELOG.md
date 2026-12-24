# MirrorLab changelog

## Unreleased

- Tests: a `slow` pytest marker (registered in `tests/conftest.py`) on the three tests that run the Node engine beside Python in `tests/test_ghost.py`; `-m 'not slow'` skips about 48 s. No product change.

- B8 automatic ghost search (V-08): the search ring was sized from the width of the analysed crop (at most 640 px), so it never passed 32 px and a thick-glass ghost of 40 px or more on a 720p or 1080p clip could not be found automatically, although the documented range is 48 px. The ring now follows the frame width (`ghost_ring_hi(frame width)` in Python, `ghostRingHi(w)` in the page), reaching 48 px from a 960 px wide frame. A known 40 px ghost on 1280x720 is found; no detection appears on the hostile no-ghost scenes, 59 ghost-free photos or 12 real clips. Two other ideas were tested and rejected on the evidence (a control-lag acceptance gate and a reflection-layer detector; tracker V-09, V-10). Tests: `tests/test_ghost.py`, `tests/js/ghost.test.mjs`. Capture protocol for a fixed-camera validation set: `docs/validation/FIELD_CAPTURE_PROTOCOL.md`.

- Browser engine (V-02): the translation stabiliser (+-10 px, no rotation or perspective) now reports `frames_at_search_bound` and `search_bound_frame_indices` in the `raw_baseline` alignment metrics, and raises a warning when more than 10% of the frames sit on the edge of its search window (the camera moved further than it can follow; before, those frames were aligned partly and said nothing). Tests: `tests/js/b1_search_bound.test.mjs`, `tests/js/b2_flow.test.mjs`. Worker golden `metrics` hashes re-recorded (only they moved).
- Second real-footage dataset (SIR2 Postcard, glass 3/5/10 mm; scripts and numbers in `docs/validation/`, tracker V-05 to V-07): B8's deconvolution removes real glass ghosts (19 of 19), but its automatic detection found none in 59 real mixtures. No code change to B8; documented.

- Real-footage check (first one; `docs/validation/`, tracker section 4a). **V-01:** B1 now reports how many frames it registered (`registration_fraction`, `unregistered_frame_count`, `unregistered_frame_indices` in the alignment metrics) (plus `unregistered_displaced_count` / `_indices`: failed frames whose picture differs from the reference's at zero shift in more than 35% of pixels, i.e. camera motion and not a moving overlay or a static featureless window) and adds a manifest warning when more than 10% of the frames are failed and displaced; before, frames ORB could not align were used unaligned in the mean, median and RPCA with no word (found on a moving-camera clip: 8 of 47 registered, the warning now names the other 39). A static camera, a flat window or a small moving overlay does not trigger it. Outputs are unchanged. Test: `tests/test_audit_r.py`.

- Audit R-09: the B7 artifact carries a `method_note` in both engines saying whether its colour scale follows each frame (`dstretch` does: its statistics are per frame, so colour changes between frames are not evidence of scene change) or is fixed (`rb_skew`, `lab_chroma`). No output bytes changed. Test: `tests/test_audit_r.py`.

- Audit 2026-12-22, second part. **R-04:** the B4 artifact now carries a `method_note` in both engines: not super-resolution, how the clip-wide median and the unsharp mask change what is visible, and that anything present in fewer than half of the sampled frames is pulled toward the background. The weights are unchanged (a `b4_bg_weight` parameter was not added: it would move forensic results and needs your decision). **R-05:** B10 records `frame_difference_reference` (median neighbouring-frame difference, an upper bound on noise), `energy_over_reference` and a `method_note` saying the gain applies to noise as well, in both engines. **R-06:** the frame-by-frame viewer says which pixels it shows (`shown at W×H of the file's W×H`), has a Larger/Smaller switch (960 or 2560 px), and with an API token asks before fetching a video over 200 MB into memory. Worker golden metrics hashes re-recorded (only the `metrics` hashes moved). Tests: `tests/test_audit_r.py`, `tests/js/b2_flow.test.mjs`, `tests/js/history_viewer.test.mjs`.

- Audit 2026-12-22 (`docs/2026-12-22-GINGER_AUDIT-Claude.md`). **R-01:** the Historic Viewer no longer prints `index / fps` as a time. `video_info` returns `timing_basis` (`pts` with the file's own `times`, `container_fps` for constant-rate files and for result videos, `unknown` for raw MJPEG and variable-rate files whose timestamps cannot be read); the page shows a time only for the first two and says "time not recorded in the file" otherwise. **R-02:** B6 returned a measured `0.0` for `unverified_edge_fraction` when an input image could not be read; it now returns `None` and the manifest's `branch_errors` names B6. **R-03:** the B2 divergence still was stretched min-max per run, so a clip with no motion looked as strong as one with motion. It is now on a fixed scale in both engines (`B2_DIV_FULL_SCALE`), the artifact records `divergence_mean`, `divergence_p99`, `divergence_max`, `divergence_contrast` and a conservative `low_signal` flag (the Python image is stamped; the page logs a warning); thresholds come from synthetic clips only. **Behaviour change:** B2 stills look different from earlier runs (darker where motion is weak). Tests: `tests/test_audit_r.py`, `tests/js/b2_flow.test.mjs`, `tests/js/history_viewer.test.mjs`.

- The 2000-frame import cap is gone. `MAX_ANALYSIS_FRAMES` is now `2**31 - 1` (no limit), so "All Frames" imports and runs every frame in the selected range, and an explicit count above 2000 is accepted by `/api/analyze`, `reimport_range` and window export. What stops an import that is too big is the RAM gate (`estimate_decode_bytes` / `ram_gate`, HTTP 413). `UNKNOWN_CLIP_FRAMES` (2000) remains only as the length guessed for a clip whose decoder reports none. The page no longer clamps Python-mode imports, result decoding or the import estimate to 2000. The B1 frame slider still ends at 2000; use All Frames and a trim range for more. Test: `tests/test_estimate_bytes.py`.

- Historic Viewer (tab 5): every run stored on the server, with its source media, result videos, exports, images and records, plus the log files in the runs folder. Videos play in the page; one the browser cannot decode (HEVC, AVI, raw MJPEG) is shown frame by frame from the server. New routes: `GET /api/runs/{id}/files`, `GET /api/runs/{id}/source/{name}`, `GET /api/runs_root/{name}` (text records only), and `root_files` in `GET /api/runs`. **Behaviour change:** the original source media can now be viewed and downloaded from a run (through the `source` route and `video_info`/`video_frame`), behind the same token and origin checks; the generic artifact route still refuses `00_source/`. Tests: `tests/test_history_viewer.py`, `tests/js/history_viewer.test.mjs`.

- The top banner can be collapsed to a slim bar with the ▲/▼ button beside the version badge; the choice is remembered.

- Seal (N-10): with `MIRRORLAB_SEAL_KEY` set, every sealed manifest gets `manifest.hmac` (HMAC-SHA256 of its bytes), bundled in the ZIP. `verify_bundle.py --key KEYFILE` (or the same env var) checks it offline. The key stays with the operator, so someone who rewrites a whole archive and fixes up the plain hashes still fails the seal; without a key the verifier only notes that a seal is present, and a key given for an unsealed bundle fails. Tests: `tests/test_seal.py`.

- Audit 2026-12-20 (`docs/2026-12-20-GINGER_AUDIT-Claude.md`). **N-01 (forensic):** with the GPU on, B4's output differed on every run (four runs, four SHA-256 values) because the GPU took whichever frames it found idle and its result differs from the CPU's by up to 2/255. The device per frame is now a fixed function of the frame index (40% on the GPU), so the same input gives the same bytes; the artifact records `reproducible` and `gpu_assignment`. **N-02/N-14:** a Python-mode job can no longer be orphaned. The page polls through connection outages of up to 10 minutes (was about 16 s), keeps Cancel visible until the server reports a terminal state, remembers the running job, and after a reload finds it again (`GET /api/jobs?active=1`) and follows or cancels it. **N-04:** uploads, runs and window exports are refused with HTTP 507 when they would leave less than `MIRRORLAB_DISK_RESERVE_GB` (default 2) free; a disk that fills during an upload is reported as such; `/api/health` returns `disk_free_gb`. **N-05:** a quota prune that cannot reach the limit now deletes nothing and refuses with 507 (it used to delete every older run and still be over). **N-06:** run parameters have ranges and allowed values, so out-of-range numbers and unknown choices are a 422 instead of being clamped silently while the manifest recorded the original. **N-07:** an unreadable `source_integrity.json` is `RECORD_DAMAGED` and refuses the job; a missing one is `unverified` with `record_state` and a warning in the manifest and the page. **N-08:** re-import, ROI re-analysis and window export verify the source hash (409 on a mismatch); an export record carries `source_sha256_at_export` and `source_integrity_status`. **N-09:** a delete that fails half-way is logged as failed, leaves a `.deleting-*` folder that the next start finishes, and counts toward the quota. **N-10:** the sealed manifest's SHA-256 is logged, returned as `manifest_sha256` and shown in the page so it can be noted outside the evidence folder. **N-11:** the hardware probe is warmed at start. **N-12:** B6 with B5 no longer copies frames into a list (`IndexedFrames`). Tests: `tests/test_hardening_n.py`, `tests/test_b4_reproducible.py`, `tests/js/job_follow.test.mjs`.

- Audit tracker Phase 1 (T1.1-T1.11, P0). Backend: the oversize-upload exception is now an `HTTPException` subclass with a middleware backstop (T1.1); `_FrameEmitter.begin()` stays re-callable until the first frame so fallback decoders can correct fps/count (T1.2); B9 picks the radius and signed contrast by luminance only, so a colourful halo can no longer hide a dark cavity, in both engines (T1.3); `VulkanHelper` start-up waits on a `_ready` event set after the self-test and `_state` is lock-guarded (T1.4); B4 keeps its frame store when B3 fails (T1.6); artifact and bundle downloads hold the run until streamed (`HeldFileResponse`) and `_scratch/`, `raw_ws/`, `seq_in/`, dot-files, `.part` files and `00_source/` are 404 from the artifact route (T1.7); `bundle.zip` defaults to the latest job, `?scope=all` archives every job (T1.8). Page: Python-mode result videos are decoded lazily for the two comparator panes only (max 3 kept, browser-RAM-gated, errors shown) instead of all at once (T1.5); a reset stops the ghost worker and deleting a remote run clears its artifacts and manifest (T1.9); the compare loupe maps banner and body rows like the wipe (T1.10); pinging the API never uploads, and uploads are single-flight per source (T1.11). Behaviour change: the default bundle no longer contains older jobs' manifests.
- Audit tracker Phase 2 (T2.1-T2.10, partial). Page: the trim window goes to the backend as exact `start_frame`/`end_frame` from `media.selected_frame_indices` (rounded seconds only as a fallback) (T2.2); Import FPS is disabled in Python mode and a manual source-fps edit updates the frame count, End Frame and file line (T2.3); engine-only controls are disabled on the other engine, B3 in the browser is titled MSRCR-Float32 instead of naming a `.pth`, and there are new Sub-pixel ECC (`b1_subpixel`, Python) and WebGPU (`gpu_mode`, browser) toggles (T2.4); profile import validates the quad and clamps numbers (T2.10); Ctrl/Meta/Alt shortcuts are no longer swallowed (T2.9); contrast fixes (T2.1). Backend: desktop Vulkan loader detection (T2.5); bounded `/api/analyze` query params and sanitised upload names (T2.6); `estimate_decode_bytes` honours the trim range and probes raw MJPEG / ffprobe media instead of returning zero, so those imports are now RAM-gated (T2.7); `OUT_COMPOSITE_VID` also finds B4 and B5 videos in both engines (T2.8).
- Audit tracker Phase 3 (T3.1-T3.10). **B1:** new `b1_anchor` (`auto`/`bezel_ring`/`exterior`/`interior`) so ORB/translation search locks onto the mirror frame and wall instead of the moving reflection on the glass; auto falls back to the interior when the surround has no structure; ECC sub-pixel refinement is off for the ring/exterior anchors (T3.1). Browser RPCA: spectral-norm initialisation (`normTwo`, `mu = 1.25/normTwo`, dual norm), 20 iterations, spectrum-chosen rank, and Huber/IRLS projection of non-anchor frames in the T>60 path (T3.2). Python sketch-lift: `tau_full` from several frames, rank-deficient QR columns dropped (T3.3). **B2:** strain is the Frobenius norm of the full Jacobian (both engines); browser LK is a 3-level pyramid and the strain map no longer has a bright border ring (T3.4). **B3:** the fallback is a luminance-only multi-scale Retinex applied as a gain (chromaticity kept), renamed `MSR-Luma-Float32` because it never was MSRCR, with a 0.85/0.15 percentile envelope across frames; `b3_gamma` now reaches the Retinexformer output; per-checkpoint architecture candidates (`CKPT_ARCH_CONFIGS`) with the failure reason in the metrics (T3.5). **B5:** `b5_max_frames` (default 24) with even sampling instead of a silent truncation; B6 pairs each B5 frame with its own source frame; browser B5 is titled as a glare heuristic without a model (T3.6). **B8:** `b8_alpha_auto` uses the estimated ghost strength, ring limit scales with width (24..48 px), Python's final deconvolution pads and rounds like the browser (T3.7). **B10:** EMA cut-offs are in Hz (1.4/0.35), not per frame, in both engines (T3.8). **ROI:** CLAHE and median-adaptive Canny thresholds in `detect_mirror_quad`, plus an Auto-Detect Mirror button with a browser heuristic (T3.9). Contact-sheet fallback renders every artifact (T3.10).
- Audit tracker Phase 4 (T4.1-T4.9). **Page:** SHA-256 uses `crypto.subtle` only after it reproduces the digest of "abc" (pure-JS fallback, `hash_impl` recorded) and large uploads are hashed in a Web Worker with the same implementation; the decoded upload buffer is released after import (T4.1). The stage loupe copies only a 24x24 patch into a reusable canvas and the comparator scratch canvases use `willReadFrequently` (T4.2). Window export warps frames lazily; exports are one-at-a-time, cancellable, show progress, warn in a background tab, and the split-screen export records a private canvas (`paintCompareFrame`) instead of the live comparator (T4.7). The side-by-side composite is a lazy array-like with a 6-frame cache instead of a second copy of both clips (T4.8). Browser B8 packs two channels per FFT (4 passes instead of 6) and caches the Wiener filter; B4 WebGPU requests adapter-maximum buffer limits, refuses oversize buffers (JS fallback) and double-buffers readback (T4.6). **Backend:** ffmpeg fallback decoding pipes raw frames (no temp PNGs) (T4.3); `FrameStore.close()`, store registration and cleanup, `_ModelRelease` for RAFT/Retinexformer, RAFT OOM -> Farneback (T4.4); jobs run on a dedicated executor and `/api/jobs/{id}` recovers from the on-disk manifest (T4.5); `OrderedPool` shares one thread pool (T4.6); zero-copy MJPEG slices and no ffprobe for in-process MJPEG/still images (T4.9). Untested here: RAFT/CUDA, WebGPU, MediaRecorder; B8 speedup not confirmed.
- Audit tracker Phase 5 (T5.1-T5.7). **Page:** a Remote Workspaces panel in Tab 4 (list, quota bar, load without re-upload via `/api/reimport_range`, bundle, delete) and an `Include original source` option for the evidence bundle (T5.1); `downloadUrlSafe` for PNG/MP4/bundle downloads so cross-origin and token-protected files save instead of opening in the tab (T5.2); a B6 `Audit` selector (`b6_candidate`: auto, B1 low-rank, B3, B4, B5) with a per-frame SSIM / PSNR / edge-recall / unverified-edge plot, worst/best-frame buttons and click-to-jump (T5.3); a sortable B9 candidate table that locks the comparator loupe on a candidate and shows rectified and source coordinates (T5.4); a 300 ms debounce for ROI and trim changes (trim changes now refresh the pre-analysis) and an `Apply to B8` button for a verified ghost offset (T5.5); decode width, B1 step and the branch selection persist in `localStorage`, the API token never does (T5.7). **Both engines:** B6 reports per-frame `ssim`, `psnr_db`, `edge_recall` (8x8-block SSIM; identical definition in `_block_ssim_psnr` and `blockSsimPsnr`) and the candidate it actually audited (`candidate`, `candidate_requested`, `candidate_fallback`); manifests share `manifest_schema: 2` and one key list, the browser manifest adds `branch_errors`, `source_integrity` (`not_rechecked`) and `export_audit_log`, and each video exported from the browser is hashed and logged (T5.6). Not run in a real browser: workspace manager, plot, tables and the export audit.
- Audit tracker Phase 6 (T6.1-T6.8). **Both engines:** B11 dark envelope (per-pixel low percentile P2-P30 of the stabilised frames, nearest rank), B12 near-IR / chroma isolation (magenta excess, R/G/B, Cr/Cb, flicker heatmap), B2 two-plane segmentation (MSAC RANSAC homographies, `depth_plane_mask`, `b2_planes` statistics); shared literal fixtures keep the engines equal. **Backend:** every bundle contains a stdlib-only `verify_bundle.py` (manifest, `CHECKSUMS.sha256`, `source_integrity.json`; exit 0/1/2), not listed in the checksums. **Page:** ruler with 1-D profile and Send-to-B8, blink and 2x2 quad comparator modes, evidence markers with a self-contained HTML forensic report, and a Live Capture sweep assistant (camera locks where offered, speed bar, sweep summary, raw-frame SHA-256, measured fps). Not run in a real browser or with a camera.
- Performance pass (no change to what is computed). **Python:** the B1 robust refit solves its k x k systems with a vectorised Cholesky on the packed upper triangle (`_spd_solve_packed`; 2.3-3.6x less CPU than the batched LU on this device, results within 1e-4 of a level), the IALM loop updates its matrices in place (bit-identical, ~24% less CPU), and the libx264 preset is `veryfast` (about 3x faster encode, smaller files at the same CRF 18). **Browser worker:** Gaussian blur uses precomputed reflected taps (bit-identical), the 5x5 bilateral filter takes its colour weight from an interpolated table instead of 13 `exp()` calls per pixel (error below 1e-6), and the IALM low-rank step projects onto the kept singular vectors, with a four-pixel blocked Gram matrix. Full-branch worker run on a 240x160, 24-frame clip: 11.6 s to 8.3 s, every output frame byte-identical. Tests: `tests/test_perf_paths.py`, `tests/js/perf_paths.test.mjs`.
- Dependencies install themselves. Run as a script, `python MirrorLab.py` now installs a missing core package (opencv-python-headless, numpy, pillow, pydantic, fastapi, uvicorn, python-multipart) from PyPI; scipy is tried but never blocks startup. In an externally managed system Python it creates `.mirrorlab-venv` (with system site packages) next to the script, installs there and restarts inside it; the next start reuses it. Importing the module (tests, `uvicorn MirrorLab:app`) never installs anything. Opt out with `--no-auto-install` or `MIRRORLAB_AUTO_INSTALL=0` (the exit message then prints the pip command). torch, torchvision, einops and huggingface-hub are never installed automatically. Tests: `tests/test_bootstrap.py`.
- Preview mode (a faster, NON-FORENSIC profile; `Preview` checkbox next to the presets, `params.preview` in the API). **Python:** the rectified ROI is capped at 960x720 and B1 skips ECC sub-pixel refinement; **browser:** B4 and B5 are skipped. Both: every artifact is labelled EXPLORATORY with `metrics.preview`, the manifest carries `mode: preview` and `preview_note` (every manifest now has `mode`, `forensic` or `preview`, a shared schema key), and the page shows a PREVIEW badge. A preview job never replaces the sealed run `manifest.json`, `bundle.zip` answers 409 for a run that only has previews (and for `scope=all` when any preview job exists), and the page refuses the evidence bundle and the forensic report for preview results. Tests: `tests/test_preview_mode.py`, `tests/js/preview_mode.test.mjs`.
- Memory and waiting: the comparator no longer decodes whole result videos. The backend serves single frames (`GET /api/runs/<id>/video_frame`, `video_info`) and the page holds a few at a time (older servers: the page decodes once and keeps lossless PNGs). With 500 frames of 1080p, tab memory with results open fell from 1193 MB to 585 MB and there is no up-front decoding (an intermediate client-only version took about 11 minutes). A frame is painted only when every visible pane has it, so picture and counter cannot disagree; slow decoding slows playback instead of skipping (about 11 fps with two streams of worst-case noise on the test phone). Frames are now decoded by OpenCV on the server, not by the browser, so pixel values can differ slightly from earlier views.
- Memory: in Python mode, preview frames are decoded with one canvas and explicitly released bitmaps. Tab memory after importing 500 frames of 1080p fell from about 920 MB to 346 MB settled (peak about 520 MB).
- Fixes found by driving the page in headless Chromium: result videos no longer warn "1 of 41 planned frames were not captured" (a millisecond-rounded duration planned a frame past the end) or call B1's identical low-rank frames suspected duplicates; the comparator's two titles no longer cover each other on narrow clips; a page served by a backend on another address uses that address instead of `127.0.0.1:8000`.
- Fix (forensic): variable-frame-rate sources are timed by their own timestamps in the Python engine (range selection, preview times, analyzed range; `source_decode.timing_basis`: `pts` or `constant_rate`). Before, `index / fps` picked the wrong frames and stated wrong times.
- The browser engine's bundle button now downloads a ZIP with `manifest.json`, `manifest.sha256`, `CHECKSUMS.sha256` and every artifact PNG (each re-hashed first), not a bare checksum list.
- Exports above 30 fps are named `_slow<factor>x`, warned about and noted in the export log (they always played slower).
- Window exports write a JSON record (source hash, request, output hash) and the Python bundle includes the record and clip, verified.
- The Python manifest records how the source stream is encoded (`source_decode.stream`: pixel format, colour space/range, bit depth, rotation).
- A failed analysis logs the removed upload (size, SHA-256) in `deletions.log` and in the error. A result image that cannot be fetched is logged instead of silently left blank.
- Fix (forensic): a time range starting past the end of the source is refused. Before, the last frame was analysed and the manifest stated the requested, non-existent range. `source_decode` now records `analyzed_start_frame`/`analyzed_end_frame` (and seconds).
- Fix (forensic): the browser engine re-hashes the source file at run start and end and seals nothing on a mismatch (`source_integrity.status`: `verified`/`unverified`, same field names as Python).
- One failing optional branch no longer discards a browser run: it is dropped, logged and listed in `branch_errors` (contact sheet and comparison video too). B1 stays fatal.
- Fix: the browser run gate uses the streamed memory model above 60 frames and counts the videos each branch really keeps.
- Fix: the Vulkan helper's shared-memory file is unlinked once both sides have it open; files left by dead processes are removed at start (they accumulated in `gpu/`).
- B8 reason texts state the real search ring (4 px to 5% of the width, 24-48 px). `.gitignore` no longer ignores every new directory entry.
- Browser engine streams long clips (more than 60 frames after sampling), with byte-identical results. The worker used to hold four float32 stacks (warped, low-rank, sparse, stabilised: 12 bytes per pixel per frame each) plus every output at once. Now the stabilised frames are re-computed on demand from the 8-bit source frames and per-frame shifts (`makeLazyFrames`, a cached, array-like list of pure per-frame functions), and B1 keeps only its anchor basis `U` and a few coefficients per frame and channel (`runB1RpcaStreamed`, built on the extracted `b1AnchorBasis` / `b1FitFrame`): `L_t` and `|S_t|` are rendered from them with the same expressions in the same order, the temporal mean and variance accumulate in the same double precision and frame order, and the display-only darkest-45% mean is sorted per pixel block. B11 selects the k-th smallest 8-bit sample from a banded 256-bin histogram (the element the sort picked, each frame read once in order) and B2 keeps two gray planes instead of one per frame. Outputs of a streamed run reach the page as `output_still` / `output_frames` chunks (16 frames) that `makeOutputAssembler` puts back before anything else sees them; the page also stopped copying every received video frame a second time. The RAM gate models a streamed run (`STREAM_MIN_FRAMES`, a fixed solver cost instead of the stacks) and `maxBrowserFramesWithin` finds the real frame count that fits. Measured at 320x192 with B1+B7+B3+B10 on 90 frames: 285 MB -> 140 MB above the source frames, and the remaining growth (about 0.25 MB per frame per eager output) comes from branches that cannot be lazy (B3's envelope, B10's moving averages, B2's accumulator). Guarded by `tests/js/golden_worker.test.mjs` (hashes of every output of the pre-change engine, 12/60/61/90-frame clips and ghost clips) and `tests/js/stream_pipeline.test.mjs` (streamed == whole for every branch, no full-copy fallbacks, memory bound, histogram vs sort, assembler, gate). Not done: the imported source frames (about 2 MB each at 960 px) and eager branch outputs still live in memory, so thousands of frames in a tab need lossless compressed or disk-backed storage on top of this.
- Fix (blocker): `index.html` did not parse. A comment inside the `CV_WORKER_SOURCE` template string contained backticks, which ended the template early and made the whole page script a syntax error (the UI was dead and 124 page tests failed). The backticks are gone and a new test fails if the page script or the worker template string ever stops parsing. The B1 residual-scale test expected 6.75, a value its quarter-level histogram cannot produce for integer data; it now expects 6.
- Fix (forensic): one failing optional branch no longer discards the job. B2, B3, B4, B6, B7, B8, B9, B10, the contact sheet and the comparison video run through `guarded()`: a failure is logged and listed in the manifest's `branch_errors`, and the branches that succeeded are still hashed, sealed and bundled. Cancellation and B1 stay fatal. The page already reports `branch_errors`.
- Fix (forensic): `unverified_edge_fraction` was `0.0` whenever B6 did not run, which reads as a measurement of nothing found. It is now `null` (Python manifest and browser worker) unless B6 ran, and the results card only shows it when it is a number.
- Security: the server refuses to start on a non-loopback `--host` without `--api-token` / `MIRRORLAB_API_TOKEN` (it used to log a warning). `--insecure-no-token` accepts the risk explicitly.
- Docs: `docs/2026-12-16-GINGER_AUDIT-Claude.md` is the current audit tracker; `tests/README.md` records the interpreter that can run the suite on Android.
- Fix (forensic): ghost estimator follow-up (review of the previous entry). A candidate now needs evidence beyond the autocorrelation peak, and `estimate_ghost`/`estimateGhost` return None with a reason otherwise: it must be the dominant peak (no comparable runner-up: `competing_peaks`, or `periodic_structure` when the rival lies on the same line, as in lattices, tiles and window grids), present in both the even and the odd frames (`inconsistent_frames`), removed by deconvolution at the candidate (residual lag-d correlation <= 10% of the peak, `residual_not_removed`) and not make the gradient less sparse than the input by more than 2% (`sparsity_not_improved`). Hard-edged rectangle scenes without a ghost gave a non-ambiguous false ghost in 11 of 45 review clips and lattices 28 of 45; over the review's 315-clip no-ghost sweep (7 textures, blur 0-3, noise 0/2/5, 3 seeds) there are now 0 detections, and no real ghost in the positive sweep came back with a wrong offset (edge scenes with a real ghost are now `None`, sharp blocky textures still exact). The browser sign test padded to a power of two while Python did not, so periodic textures split the engines; both now pad identically, ties between frames are not votes, and the fixtures (edge, lattice, window, mild-lattice-with-ghost) are asserted identical in both engines with the same offsets, ambiguity flags and None-vs-detected. An ambiguous result carries no confidence and the readout says "Possible ghost or periodic structure; not applied". "No ghost evidence" and B8's skip text now say a faint or soft ghost can go undetected, and `engine_notes` state that the Python pre-analysis estimates on the rectified ROI while the browser crops the ROI box with a mask.
- Fix (forensic): ghost detection and B8 were unreliable and unsigned. One estimator, `estimate_ghost` (Python) / `estimateGhost` (browser), now serves the pre-analysis and B8 in both engines: a Laplacian-whitened autocorrelation summed over up to 12 frames (mask-overlap and zero-lag normalised, central crop of at most 640x384 so offsets stay exact), a candidate must be a strict local maximum in the 4-24 px ring with prominence >= 0.10 over the median at its radius and >= 8 robust sigmas, so blurred and textured scenes without a ghost give `None` (the old code returned 4 px peaks and 'detected' 15 px on texture). The sign is resolved by deconvolving +d and -d and keeping the sparser gradient (lower L1/L2, unanimous over 4 frames and >= 0.5% apart), otherwise `direction_ambiguous` with both candidates (a weak ambiguous peak is reported as no evidence); (-12, 6) now returns (-12, 6), not (12, -6). B8 auto mode with no evidence or an ambiguous direction writes nothing, logs why and records it in the manifest's new `branch_skips` with `auto_detected: false`; applied runs record `source` (`manual`/`automatic`), `confidence`, `direction_ambiguous` and the measured `mean_level_change` (flat levels drop ~19% at a = 0.22). The browser pre-analysis searched horizontal lags only; it now runs the same 2-D estimator in a worker, and both pre-analysis readouts show offset, confidence, ambiguity or 'no ghost evidence'. Thresholds are tuned on synthetic fixtures only (sharp ghosts down to a ~ 0.20, blurred 1-2 pass binomial down to ~ 0.25, 3 pass at 0.35; not validated on real footage), and strongly axis-aligned lattice structure can still produce weak candidates (they must also win the sign test or be strong).
- Fix (forensic): B9 follow-up. Footprints of up to 64 significant peaks are excluded from the texture floor while at most 8 candidates are reported (`cap_reached`, `candidates_omitted`, `significant_peaks`, `peak_bound_reached`), so 9 and 12 lenses on one clip no longer collapse; the limits text now says oversize or hollow lenses can give several arc hits (`candidate_count` is not a lens count) and states the report cap; the title says "suppressed by texture/z gate" and the results card wraps the limits text.
- Fix (forensic): B9 texture floor no longer rejects real lenses. The floor (99th percentile of |signed contrast|) is now measured with every significant peak's footprint (square of half-size 2 x its outer ring radius) excluded, so several lenses, large discs and small clips are found (2 to 5 lenses, solid disc R30, a 120x90 clip: all found; up to 8 candidates). Known limit: a hollow ring wider than the largest search scale (R24) is reported on its dark arcs, not as one lens. Disclosure: B9 metrics now carry `texture_rejected` (peaks with contrast >= 12 removed by the z or texture gate, with ratio and reason), `limits` (a zero-candidate result does not prove there is no lens on blocky/textured footage), and the title/readout show the suppressed count. The engine-parity fixture is now coloured and textured.
- Fix (forensic): B9 follow-up. z is now taken on the unrectified signed contrast (the half-rectified map made z vacuous: white noise peaked at z 9-12; it now peaks at <= 6.0), and a candidate must also exceed 3x the clip's own texture floor (99th percentile of |signed contrast|) so block-DC and blurred-noise backgrounds are rejected (measured peak/floor <= 2.5 on false-positive clips; the ring+centre is >= 5x on sigma_dc 5 blocks). Trade-off: a lens on strong block structure (sigma_dc >= 10) is no longer detected. The two engines now use the same luma/chroma definitions (parity test), `score` is documented as symmetry-weighted contrast, and the Sensitivity slider is labelled Heat-map gain.
- Fix (forensic): B9 lens glint always flagged lenses because scores were divided by the clip maximum (the top pixel was always 1.0). Scores are now raw luminance contrast in levels; a candidate `{x, y, radius, score, z, source_xy}` needs a robust z = (raw - median) / (1.4826 MAD) of the clip's own score map >= 8 and luminance contrast >= 12 levels (colour excess alone never qualifies; chroma is a local inner-vs-ring excess). Search radii and the minimum spacing scale with rectified width / 440 in both engines, `source_xy` is the candidate mapped through the inverse B1 rectification homography (reference frame; browser engine adds the ROI crop origin), the heat map uses a fixed scale, and metrics record `thresholds`, `peak_z`, median/sigma and units. The sensitivity slider now only changes heat-map gain. Thresholds are tuned on synthetic clips only; not validated on real footage.
- Fix (forensic): a full-range browser import (no end, or end at the clip end) planned a phantom final frame (a 2 s clip at 10 fps planned 21 frames), which showed a false incomplete banner with `requestVideoFrameCallback` and captured the last real frame twice without it. The grid now has `ceil(span*fps)` frames when the range ends at the clip end (a mid-clip end stays inclusive); the Import Modal estimate and the probed `totalFrames` use the same count. `seekOnce` keeps waiting if a new seek has started when `seeked` fires.
- Fix (forensic): follow-ups to the browser import capture. A retry after a timed-out seek no longer trusts `currentTime` (a pending seek already reports its target) and forces a real seek away and back; seeks aim at the middle of the frame interval; where `requestVideoFrameCallback` exists the presented `mediaTime` is read and stored as the frame time and a frame more than half a frame from the plan is counted missing, byte-identical consecutive frames are flagged as suspected duplicates, and the manifest `source_decode` records `frame_identity_verified` with a reason (false for assumed/measured/resampled grids, no rVFC, duplicates). Frames excluded only by the user's budget are reported as `truncated_by_budget` (info, `decode_complete` stays true) instead of loss. `summarizeImport` dedupes the plan and reports an empty plan as incomplete; `seekVideoExact` fails fast on a video `error`; unused `seekVideoSafe` removed.
- Fix (forensic): browser-mode import no longer drops frames silently. Video frames are captured by seeking to each planned time (the real-time `requestVideoFrameCallback` playback capture that skipped frames on slow devices is gone) and a seek that never completes is retried once, then counted missing; five consecutive failed seeks end the import with `decode_complete: false` and a reason (the stall watchdog no longer resolves as success). Frame-budget and 5000-frame caps, failed JPEG decodes and the 50 000-slice MJPEG index cap are counted into `missing` with a reason, and the seek path keeps the chosen sampling mode (`step` is never spread). New `summarizeImport(planned, captured)`; the shortfall shows in the persistent decode banner and in the browser manifest's `source_decode` block (same keys as the backend, plus `index_basis`, `sampling_mode`, `grid_fps`, `grid_fps_origin`). Seek times use the container framerate or, when none was read, a reported assumed grid.
- Fix (forensic): `H264Writer` silently replaced any frame rate above 120 (or below 1) with 15 fps, so 240 fps evidence was re-timed; it now writes the given rate (0.1 to 1000, in both the libx264 and OpenCV mp4v paths) and raises `ValueError` for NaN, infinite or out-of-range rates instead of substituting one.
- Fix (forensic): frames lost while decoding are no longer silent. Every decoder (OpenCV, MJPEG parser, FFmpeg) now reports `planned_count`, `missing_indices` (capped at 10000, exact `missing_count`), `decode_complete` and a `decode_warning` (also `decode_notes`: 50 000-slice index cap, truncated last JPEG, stream safety cap; undecodable and under-32-px JPEGs count as missing). They appear in the analyze/reimport/reanalyze `media` response, the window-export response, the job log (`WARNING: ...`) and the manifest's new `source_decode` block, and the page shows a persistent "source not fully decoded" banner. FFmpeg cannot name its missing frames: its shortfall is an estimate from the container duration. An OpenCV container count overstated by at most 2 frames (clean end of stream after every earlier planned frame) is not loss: it stays complete and is recorded as `container_count_mismatch` plus a `decode_notes` entry.
- Fix (forensic): clips longer than ~2500 selected-range frames (about 83 s at 30 fps) were decoded by per-index seek, which drifts on B-frame streams and returned wrong frames. `decode_media_frames` now always decodes with one sequential grab loop (a seek only skips to a verified `start_f`); per-index seek remains only as a last resort when the sequential pass yields nothing, and the decode metadata records `seek_fallback` (also in the analyze response's source info).
- Fix (forensic integrity): `bundle.zip` no longer re-blesses tampered evidence. Every artifact and video is hashed while it is copied and compared with the manifest value; a mismatch, a missing file or a path leaving the run root returns 409 naming each file. Archive paths now equal manifest `rel_path` (new `video_rel_path`, `bundle_layout`), the bundle holds every job manifest, `source_integrity.json` and `manifest.sha256` (source media with `?include_source=1`), and B5's unstamped clean image is a manifest entry (EXPLORATORY, `internal`, hidden in the UI).
- Security: the backend no longer allows origin `null` by default (new `--allow-file-origin`), refuses foreign-origin API reads and POST/DELETE with 403, rejects non-loopback `Host` headers with 400 on loopback binds, and CORS is outermost so 401s carry CORS headers (also under `uvicorn MirrorLab:app`).
- Fix: without `crypto.subtle` (plain-HTTP origins) the page stored a 32-bit FNV value labelled `_non_crypto_fallback` as `sha256`; every page hash (source, artifacts, CHECKSUMS) is now a real SHA-256 from the one pure-JS implementation, and the manifest environment records `hash_impl`.
- Fix (evidence loss): a disk quota (`--max-runs-gb`) no longer deletes old runs by default. New `--quota-action refuse|prune` (default `refuse`, env `MIRRORLAB_QUOTA_ACTION`) refuses an upload that would exceed it with HTTP 507 (usage, limit, how to raise it), checked from Content-Length before writing and again after storing (only the new run is removed); `prune` keeps the old behaviour. Every deletion (quota prune or `DELETE /api/runs/{id}`) appends a line to `<runs-dir>/deletions.log`. The page shows the 507 message as an error.
- Tests: pytest fixtures for the backend and a Node harness for the page and CV worker (`tests/README.md`).
- Fix: choosing a new source (upload, drop or demo clip) now clears the previous one's bytes, hash, framerate probe, frames, ROI, results, manifest and run id, and unfinished upload/import work for it is discarded, so two files can no longer be mixed.
- Fix: a run's manifest and results are attributed to the source captured when it started; a run overtaken by a new source is discarded (browser and Python engines), loading a file or demo is disabled while it runs, previous results are replaced only after a run succeeds (a failed run no longer leaves a half-cleared Results tab), and the window export names its download after the run it was requested for.

## 0.9.3

The backend is renamed from `server092.py` to `MirrorLab.py`, and from this release versions are
tracked in git instead of as a new file per release. The version string is updated in the backend
and frontend. Saved browser settings start fresh (the storage key is now `mirrorlab_v093_settings`).
0.9.3 contains everything in the sections below; their file names are the ones in use when they
were written.

### Performance (pixel output unchanged)
Measured per operation on 1614x908 frames (best of five), on the development phone:

| Operation | Before | After |
|---|---|---|
| B4 sliding median, Python (3 to 5 frames) | 94-154 ms | 2-4 ms |
| B4 sliding median, browser (5 frames, 480x270) | 28 ms | 10 ms |
| B8 Wiener deconvolution | 228 ms | 163 ms |
| B1 RPCA lift, one batch | 110 ms | 61 ms |
| B1 RPCA soft threshold | 6.7 ms | 2.2 ms |

All raw frames handed to the H.264 encoder by a full 1080p run are identical before and after.

### Quality
- **Contact sheet** (both engines) shows every result in a 3-column grid. It used to stop after six,
  which with all branches selected meant B1 only.
- **Evidence bundle** is built under a temporary name and renamed into place, so overlapping
  downloads cannot corrupt it. PNG and MP4 entries are stored without recompression.
- `/api/reanalyze_roi` reports out-of-memory as 413 like the other endpoints.
- Browser settings saved by 0.9.2 are carried over.
- Added `README.md`.

### Measurements in the sections below
Measurements were taken on the development phone (Snapdragon SM8850, Adreno 840,
~4–6 GB free RAM, Termux/proot, `OPENBLAS_CORETYPE=ARMV8`).

## Release review fixes

### Evidence integrity and provenance
- **Source changed during a job:** the job now ends in `error`. The run-root `manifest.json` (what `bundle.zip` packages) is left as it was. The job's own manifest records the MISMATCH, and `source_sha256` is always the hash from the start of the job.
- **B3 partial fallback:** if Retinexformer fails on some frames, the title and `metrics` (`retinex_backend`, `msrcr_fallback_frames`) say which frames used MSRCR.
- **FFmpeg fallback framerate:** `fps_source` is `container` only when ffprobe actually returned a rate. Otherwise the client hint or assumed default is used and reported. `output_fps`, the frame indices and the frame range now account for autofit subsampling.

### Behaviour
- **Autofit sampling:** Python now rounds like the browser, so both engines pick the same frames (11 frames, 4 picks: `[0,3,7,10]`; previously Python gave `[0,3,6,10]`). Server-side autofit results can differ from earlier runs.
- **B4 sharpening 0** really disables sharpening in the browser. It used to become 0.55.
- **B5 failure** no longer discards the job: it is recorded in the manifest's `branch_errors`, shown in the UI, and the other branches are sealed. B5, the contact sheet and the comparison video now have memory stages.
- **`MIRRORLAB_CORS_ORIGINS`** now applies to `python server092.py` (`--cors-origins` still wins).
- **Invalid numeric `params`** are rejected by `/api/run` with 422 before any work starts.

### Server robustness
- **Upload cap:** an oversize `/api/analyze` body is refused (413) before it is spooled to disk. Copying and hashing run off the event loop.
- **Disk quota** only prunes run workspaces (folders with `00_source/`), skips runs in use by a job or request, and reports what it deleted (`pruned_runs`).
- **Delete** cannot race a new job, and is refused while a request is working in the run.
- A non-ASCII token header returns 401, not 500. B9 and B10 mean passes can be cancelled.

## Streaming pipeline rework (memory bounded by frame size, not clip length)

**Problem:** the backend decoded every frame into Python lists and stacked whole clips as float32
arrays (RPCA held several `T × H × W × 3` float matrices). 250 frames of 1080p were refused with
"needs ~10.3 GB RAM" even at the 960 px cap, and native resolution would have needed tens of GB.

**Result:** 250 frames of 1080p (1460×850 rectified ROI, native resolution) now run end to end.
B1 peaks at about 1.1 GB private RAM with large stores memmapped to disk, against a refusal at
10.3 GB before. B1 time is about 92 s; the old code needed 66–72 s for just 40 frames at 960×720.
Full-run numbers are in "Verification" below.

### Loading
- **Sink-based streaming decoder:** `decode_media_frames`, the ffmpeg path and the MJPEG slicers push each frame to a consumer as it is decoded. Callers that pass no sink still get a list, so existing callers keep working.
- **`PrefetchSink`:** a bounded queue (depth 4) plus a worker thread, so decoding (which releases the GIL) overlaps with analysis.
- **Streams without a reported frame count** are decoded in two passes: count with `grab()`, then decode only the selected frames. The whole stream is never buffered.
- **Seek verification:** after `cap.set(POS_FRAMES)` the position is read back. On a mismatch the decoder reopens the file and reads sequentially, instead of silently returning the wrong frames.
- **Analysis on the fly (`AnalysisCollector`):** keeps only the preview JPEGs, at most 48 grayscale frames for the motion/ROI profile, and the middle frame.
- **Window export streams through the H.264 writer** at the native capture size.
- **The import RAM estimate (`estimate_decode_bytes`, and the frontend's `estimatePythonBytes`) now models the streaming working set:** frames in flight, 48 grayscale frames and the preview JPEGs.

### Storage
- **`FrameStore` / `FrameStoreWriter`:** a uint8 frame container that lives either in RAM or as a memmapped scratch file under `02_jobs/<job>/_scratch/`. It supports `slab()` and `band()` row-band reads for temporal statistics. The scratch directory is always removed when the job ends.
- **`MemoryPlanner`:**
  - Keeps small stores in RAM: at most 256 MB in total and at most 10% of `MemAvailable`. Everything else is memmapped.
  - The page cache makes a memmap as fast as RAM for these sequential passes. Measured: 92 s with disk stores vs 95 s with RAM stores.
  - Each decision is logged with its reason. `MIRRORLAB_FRAME_STORE=auto|ram|disk` forces a choice.
- **`H264Writer` / `StreamedOutput`:** every branch video is piped frame by frame into libx264 (with the OpenCV `mp4v` fallback). Videos are never assembled in memory.
- **Banded temporal median:** works in row bands of ≤48 MB, in parallel. Never more than one band is materialised.

### B1: sketch-and-lift RPCA (new method)
A full-resolution RPCA on a 1460×850×250 clip is a 3.7 M × 250 float matrix per channel, decomposed
iteratively. B1 instead:
1. Runs IALM-RPCA on a **low-resolution sketch** of at most 160 anchor frames (≤65 k pixels, rank ≤6 per channel).
2. Fits robust temporal coefficients for every frame and orthonormalises them into a basis `Q` (QR).
3. **Lifts** the low-rank model to full resolution with batched BLAS: `A = Σ F_t Q_tᵀ`.
4. Makes one robust refit pass with soft-threshold shrinkage, which removes the sparse foreground from `A`.

The low-rank frame `L_t = A·Q_t` is rendered on demand and never stored, so memory is O(pixels × rank).
The transmission estimate (per-pixel mean of the darkest 45%) uses 64 evenly spaced frames from the model.

### B1 alignment quality
- ORB detection at ≤1920 px. It was previously downscaled; full-resolution ORB measured +0.2 dB consistency.
- **ECC sub-pixel refinement** in rectified space, at ≤512 px with a pre-blur. A correction is accepted only if the correlation improves and the largest corner displacement is ≤3%. The frame is re-warped from the source, so there is still a single interpolation. Measured +2.8 dB inter-frame consistency (27.9 → 30.8 dB at 40 frames).
- Alignment metrics (ORB-registered frames, ECC-refined frames, mean correction in px) and per-phase timings go into `metrics`.
- New params: `b1_subpixel` (default on) and `analysis_res`. The `analysis_res` cap is `native` = 1920×1080 (the default; it was hard-capped at 960×720 before), `1280` = 1280×960, or `960` = 960×720. The frontend has a matching "Analysis Resolution" select under B1.

### Parallelism (cv2/numpy/BLAS release the GIL)
- **`OrderedPool` / `parallel_frames`:** per-frame work runs on 4 threads with at most `workers+2` frames in flight, and results are handed back in order, so the encoders and stores see the original sequence.
  - **Parallel:** B1 alignment (thread-local ORB/BFMatcher), the B1 output render, B2 Farneback pairs, B3 MSRCR, B4 restore (CPU path), B6, B7, B8 and the B9 render.
  - **Sequential by design:** RAFT and the Retinexformer model (one GPU model each), and the Vulkan B4 helper (one pipe).
- **`numeric_pool`:** band- and channel-parallel numeric kernels (median bands, RPCA lift, refit and transmission).
- **Measured B1 speed-up** (250 × 1460×850): 164 s → 92–95 s.
  - decode+align+encode: 53 → 34 s
  - median+RPCA: 77 → 35 s
  - outputs: 31 → 24 s

### Other speed fixes
- **MSRCR (the B3 fallback):** large-σ Gaussians (σ 60/180) are computed on an area-downsampled pyramid level. At σ=180 the direct 1081-tap kernel took 1.93 s per frame; the pyramid takes 0.011 s, with a mean log-domain difference of about 1e-4. Before this, B3 alone took more than 8 minutes on 250 frames at 1080p.
- **`_shrink`:** in place, `x − clip(x, −τ, τ)`.
- **Refit histogram:** computed on 1 in 4 batches. It only sets the display scale of the sparse video.

### Quality vs the old pipeline (synthetic 1080p clip with known ground truth, 40 frames, 960 cap)
| | old | new |
|---|---|---|
| Stabilised PSNR vs GT | 21.18 dB | 21.48 dB |
| RPCA transmission PSNR | 18.13 dB | 18.45 dB |
| Temporal median PSNR | 21.91 dB | 22.19 dB |
| Inter-frame alignment consistency | 29.7 dB | 30.8 dB |
| Time / peak RAM | 66–72 s / 2.5 GB | 19.8 s / 605 MB |

At 250 frames, native resolution: stabilised 22.0 dB, median 22.5 dB, consistency 32.9 dB.

### Reporting (user-level)
- **Job log:**
  - One memory line at the start: free RAM and the store policy.
  - Per store: where it lives (RAM or memmapped disk), its size and why.
  - Per branch: duration and process-wide peak private RAM.
  - B1: an alignment line (ORB/ECC counts) and a timing line.
- **Manifest:** a new `resource_usage` section (`peak_private_mb`, per-stage peak and duration, frame-store decisions).
- **Frontend:**
  - Python mode logs the server GPU compute status (device, self-test verdict, transport).
  - The RAM line explains that frames are streamed.

### B4 output cap
- The output cap was raised from 1440×1080 to **2560×1440** in both engines (the Python, JS and WebGPU paths), keeping parity.

### Follow-up: hybrid GPU+CPU B4 and leaner browser worker input (2026-12-14)
- **B4 schedules frames across GPU and CPU together:**
  - Every frame goes through the 4-thread CPU pool. A worker that finds the Vulkan helper idle hands its post-filter to it; otherwise it runs the OpenCV path. Nobody waits on the GPU.
  - Measured on 250 frames at 1460×850:

    | Mode | Time |
    |---|---|
    | Sequential GPU (before) | 84.8 s |
    | CPU only, 4 threads | 67.1 s |
    | **Hybrid** | **24.6 s** (159 frames on GPU, 91 on CPU) |

  - The GPU and CPU paths are parity-tested within 3/255. `metrics.compute` and the job log record the split, e.g. "GPU 159 / CPU 91 frames".
- **Browser engine: the worker receives only what it reads.**
  - Before, the page structured-cloned **every** imported full-resolution RGBA frame into the worker.
  - Now it applies the frame sampling first (`pickWorkerFrameIndices`, which mirrors the worker) and transfers only those frames.
  - When "mask outside ROI" is on, each frame is cropped to the ROI box plus 16 px. The box origin is aligned to 4 px, so the stride-4 translation search visits the same pixels.
  - The worker drops each source frame as soon as it is warped.
  - A log line states the frames, the crop and the bytes sent vs before. The run RAM gate uses the new sizes.
  - Verified bit-identical to the old path for every branch (step and auto-fit sampling). Without the mask, frames are not cropped, because the unmasked translation search uses the whole frame.

### Follow-up: source integrity, step consistency, CSS, full re-verification (2026-12-14)
- **Source integrity check:**
  - The SHA-256 computed while the upload streams in is now saved to `runs/<id>/source_integrity.json`.
  - Every job re-hashes the stored source at start and again at the end, logs the result, and writes `source_integrity` (status, hashes, times) into the manifest.
  - On a mismatch the job is refused with both hashes in the error.
  - Runs created before this change have no record. They run normally and are reported as "unverified", with the current hash recorded.
  - Tested: untouched → `verified`; one flipped bit in `00_source` → job refused with `MISMATCH`; record deleted → `unverified`.
- **Same frames in both engines (Python mode):** the server samples the original file, while the run's frame step refers to imported frames, which were already stepped. The job now sends import step × run step, capped at the server's maximum of 30 with a warning. A log line states the combined step. Auto-fit sampling is unchanged, since it spreads N frames over the time range in both engines.
- **Tailwind rebuilt:** `px-1`, used by the new Analysis Resolution select, was missing from the inlined CSS.
- **`CLAUDE.md` intro corrected:** line counts, the inlined CSS rather than a CDN, the side builds, and the check commands.
- **Full end-to-end rerun** (250 × 1080p, native, every branch, through the API, with the hybrid B4, heap trim and integrity check):
  - Job **156 s**; peak private RAM **1.43 GB**; integrity `verified`; all videos complete; no scratch files left; idle RSS after the job 481 MB (it was 1030 MB before the trim).
  - B4 took 19.3 s, with GPU 149 / CPU 101 frames.
  - The device was in a faster state than in the earlier 366 s run: 7.2 GB vs 4.4 GB free, and B1, whose code is unchanged, took 32 s vs 80 s. So most of the overall speed-up is device state, not code.
  - Peak RAM was about 300 MB higher than the earlier 1.13 GB, mostly from B4 onward, where the hybrid B4 has more output frames in flight. It is still under 1.5 GB.

### Heap release
- After each job the server runs `gc.collect()` + glibc `malloc_trim(0)` (`release_heap_to_os`). Before this, an idle server kept the job's peak RSS. After four back-to-back jobs, idle RSS levels off at about 690 MB rather than growing; that is consistent with per-thread OpenBLAS/OpenCV buffers, not a leak.

### Verification (end to end, through the HTTP API)
- **Full run:** 250 frames of synthetic 1080p MJPEG, native resolution, every branch (B1–B4, B6–B10, contact sheet, comparison video).
  - Upload+analyze took 9.9 s; window export 13.9 s; the job **366 s**; peak private RAM **1.13 GB** (sampled externally: 1127 MB).
  - Per branch: B1 79.5 s, B2 47.9 s, B3 41.5 s, B4 84.8 s (Vulkan), B7 17.8 s, B8 33.7 s, B9 5.9 s, B10 27.3 s, B6 7.2 s.
  - All 13 videos are H.264 with all 250 frames. B4 is 2474×1440; the comparison video is 2920×850. No scratch files are left.
- **Cancellation:** stops 0.5 s after the request, removes the scratch dir and trims the heap (453 → 196 MB). The next job runs normally. The only remaining child process is the persistent Vulkan helper, which is by design.
- **Other endpoints:** `reimport_range` (100 frames) and `reanalyze_roi` work.
- **Small-file regression suite:** passes. AVI 29.97 fps is reported as `container`; raw MJPEG as `assumed_default` or `client_user`; all branches run on a 140×104 ROI; the mmap MJPEG path works.
- **Browser worker:** all branches run under Node. WebGPU B4 is bit-exact with JS B4.
- `python -m py_compile server092.py`; `node --check` on the page script.

### Not verified
- The UI was not clicked through in a real browser.
- WebGPU was not tested in the phone's Chrome.
- The browser engine still keeps the imported RGBA frames in the page, which the UI needs for scrubbing. The worker now receives only the sampled, ROI-cropped frames (see the follow-up above). The import-modal estimate stays conservative because the ROI is not known at import time.

## GPU work
- **Vulkan helper (`gpu/mirrorlab_gpu.c`, `gpu/b4post.comp`, built by `gpu/build.sh`):**
  - The B4 post-filter (resize, 5×5 bilateral, separable Gaussian unsharp) runs as 3 shared-tile compute passes.
  - Memory types are tuned: host-visible input, device-local work buffers, host-cached output.
  - A shared-memory transport (ops 3/4) avoids pipe copies.
  - Result: 4.2 ms per 960×720 frame vs 5.3 ms on CPU. The startup self-test enables it only if it is ≥10% faster. Parity: max diff ≤3/255.
  - `MIRRORLAB_GPU=auto|on|off`; `MLG_TIMING=1` prints timings.
- **WebGPU for browser B4:** the WGSL kernels are self-tested against JS before use, and the path falls back to JS. `metrics.compute` records which path ran. Verified as bit-exact against JS on Dawn/llvmpipe, but not yet tested in the phone's browser.

## Earlier fixes in this release cycle
- **Framerate provenance:**
  - The browser reads AVI `strh`/`avih` and MOV/MP4 `mdhd`+`stts` headers.
  - Raw MJPEG asks the user for a framerate, since the format has no framerate field.
  - The backend reports `fps_source` (`container` / `client_user` / `assumed_default`).
- **RAM gate:** both engines refuse imports and runs that would not fit, with the reason and concrete suggestions. The backend reads `/proc/meminfo`, and the Import Modal refreshes the server's free RAM itself.
- **Inline Tailwind build:** works offline, uses system fonts, and passes a small-screen/accessibility check.
- **Engine parity:** B4/B8 use the same method in both engines (parity-tested within 3/255). Every artifact carries `metrics.engine`/`metrics.method`, and manifests carry `engine_notes`.
- **ARM:** `OPENBLAS_CORETYPE=ARMV8` is set automatically on ARM Linux before numpy is imported. Without it, the pip OpenBLAS hits SIGILL on some Android CPUs.
- A review pass fixed 9 issues (see the session notes in `GPU_PLAN.md` / `CLAUDE.md`).
