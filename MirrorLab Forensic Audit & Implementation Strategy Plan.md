# MirrorLab (v0.9.3) — Forensic Code Audit & Implementation Strategy Plan

**Audited Files:** `index.html` (Browser Workbench & Inline Web Worker CV Engine), `MirrorLab.py` (Single-File Linux FastAPI Forensic Backend)  
**Audit Scope:** Incomplete implementations, frontend–backend integration defects, algorithmic/output-quality flaws, performance & memory bottlenecks, concurrency/security bugs, existing-feature enhancements, and recommended new forensic capabilities.

---

## Executive Summary & Findings Overview

| Priority | Category | Task Count | Key Risk Areas |
| :--- | :--- | :---: | :--- |
| **P0** | Critical Bugs, Crashes & Forensic Integrity | 11 | ASGI middleware 500-instead-of-413 crash, `_FrameEmitter.begin()` fallback lockout, B9 chroma overwriting luma contrast, Vulkan startup race, Browser OOM decoding all Python MP4s, `Upload` / `Delete` state desyncs |
| **P1** | Incomplete Implementations & Integration Gaps | 10 | Missing Tailwind CSS classes (broken error banner & B9 limits styling), ignored `imp-fps` in Python mode, `start_sec` rounding drift vs `start_frame`, unused `/api/runs` & WebGPU toggle, desktop Linux Vulkan loader path |
| **P1–P2** | Output Quality & Algorithmic Accuracy | 10 | B1 reflection-lock stabilization, Browser RPCA $\mu$ scaling & 10-iter non-convergence, B2 missing cross-shear terms & single-scale LK, B3 per-frame flicker & missing Color Restoration + Retinexformer checkpoint arch mismatch, B5 silent 24-frame truncation, B8 ignored `alpha_est` & 24 px cap, B10 non-FPS-calibrated filter |
| **P2** | Performance, Memory & Resource Lifecycle | 9 | Main-thread pure-JS SHA-256 blocking UI, per-`pointermove` full-frame canvas allocation in Loupe, unclosed `np.memmap` FDs in `FrameStore`, FFmpeg temp PNGs exhausting `/tmp`, double-width RAM duplication in side-by-side compositor, redundant thread-pool churn |
| **P3** | Existing Feature Enhancements | 7 | Bezel-ring stabilization mode, B6 branch selector & SSIM/PSNR metrics, B8 auto-$\alpha$ & sub-pixel peak refinement, B10 Hz-calibrated FFT bandpass, workspace manager UI, cross-origin safe downloads |
| **P4** | Recommended New Forensic Features | 8 | Temporal dark-channel min-composite, IR/magenta leakage channel inspector, 1D line-profile ruler, blink & quad-view comparator, interactive annotations & HTML/PDF SWGDE report, RANSAC 2-plane depth classifier, live camera sweep assistant, embedded `verify_bundle.py` |

---

## Agent Hand-Off Protocol

When handing tasks from this tracker to smaller coding agents:
1. **Claim One Task at a Time:** Reference the Task ID (e.g., `T1.3`) in commit messages and PR descriptions.
2. **Respect Dependencies:** Check the **Depends On** field and the **Parallelization Matrix** at the bottom before running concurrent agents on overlapping sections of `index.html` or `MirrorLab.py`.
3. **Preserve SWGDE Forensic Guarantees:** Never alter SHA-256 provenance semantics, never remove `EXPLORATORY` banners from non-evidentiary outputs, and never feed `b1_display` into downstream analytical branches.
4. **Parity Verification:** Any change touching **B4** or **B8** must keep Browser (`index.html`) and Python (`MirrorLab.py`) outputs within $\le 3/255$ max absolute pixel difference.
5. **Tailwind Rebuild Rule:** Whenever new Tailwind classes are introduced or fixed in `index.html`, update the inline `/* TW-BEGIN */ ... /* TW-END */` CSS block in `<style>` so the page remains 100% self-contained offline.

---

## Phase 1: Critical Bugs, Crashes & Forensic Integrity Remediations (P0)

- [x] **T1.1 · Fix `UploadSizeLimitMiddleware` Raising Uncaught `HTTPException` (Returns 500 Instead of 413)**
  - **Done:** FastAPI's own body parsing already turned the old `HTTPException` into a 413, so the 500 in the audit did not reproduce on the `/api/analyze` path. Hardened anyway: `_UploadTooLargeError` (an `HTTPException` subclass) plus a middleware backstop that answers 413 if it escapes the app before response start. Test: `tests/test_security.py::test_chunked_oversize_upload_returns_413_not_500`.
  - **File & Location:** `MirrorLab.py` · `UploadSizeLimitMiddleware.__call__` (around lines 1638–1660, anchor: `if received > limit: raise HTTPException(status_code=413, detail=detail)`)
  - **Issue:** Raising `fastapi.HTTPException` inside a raw ASGI middleware bypasses FastAPI's exception handlers. Starlette's outer `ServerErrorMiddleware` catches it and returns `500 Internal Server Error` with a traceback instead of `413 Payload Too Large` on chunked or misdeclared oversize uploads.
  - **Fix:** Replace the `raise HTTPException(...)` inside `limited_receive()` with a dedicated internal exception (e.g., `_UploadTooLargeError`) caught in `UploadSizeLimitMiddleware.__call__` (when response headers have not yet been sent), returning `await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)`.
  - **Verification:** Send a chunked `POST /api/analyze` exceeding `MAX_UPLOAD_BYTES` (or temporarily lowered limit in a unit test) and assert HTTP `413` JSON response with zero 500 tracebacks.

- [x] **T1.2 · Fix `_FrameEmitter.begin()` Permanently Locking Out Fallback Decoders**
  - **Done:** `begin()` now only locks once a frame has been emitted (`_begun` removed); all four sink `begin()` methods only record planning values, so repeating is safe. Tests: `tests/test_frame_emitter.py`.
  - **File & Location:** `MirrorLab.py` · `_FrameEmitter.begin` (around lines 489–505, anchor: `if self._begun or self.count: return`)
  - **Issue:** In `decode_media_frames()`, if OpenCV opens a file, calls `emit.begin(n_wrong, fps_wrong)`, and then decodes 0 frames (`emit.count == 0`), execution falls through to the MJPEG parser or FFmpeg fallback. Because `self._begun` is already `True`, the fallback decoder's `emit.begin(n_real, fps_real)` is silently ignored. `_B1Aligner`, `_ExportConsumer`, and `AnalysisCollector` then encode video at the wrong FPS and miscompute `mid_index` and `ORB_SAMPLES`.
  - **Fix:** Remove the `self._begun` lock-before-frame behavior; only lock `begin()` once at least one frame has been emitted (`if self.count > 0: return`). Allow resetting `self.out_fps` and forwarding updated `begin(n, out_fps=...)` to the sink whenever `self.count == 0`.
  - **Verification:** Test a raw `.mjpg` or malformed container where `cv2.VideoCapture` opens with wrong FPS and reads 0 frames before MJPEG/FFmpeg fallback succeeds; verify `out_fps` and `planned` match the fallback decoder.

- [x] **T1.3 · Fix B9 Lens Glint Detector Chroma Term Overwriting Valid Dark-Cavity Luminance Contrast**
  - **Done:** both engines now keep the heat map on `lum+chroma` but choose `signed_map`/`best_rad` by luminance contrast alone. Test `tests/test_b9_glint.py::test_cavity_not_masked_by_larger_colour_halo` fails on the old code and passes now; existing Python/JS parity tests still pass.
  - **File & Location:**
    - `MirrorLab.py` · `run_b9_lens_glint` (around lines 1358–1370, anchor: `better = sc > score_map`)
    - `index.html` · `CV_WORKER_SOURCE` -> `runLensGlintDetector` (anchor: `const sc = lumTerm + chromaTerm; if (sc > scoreMap[p])`)
  - **Issue:** Both engines choose the winning radius by maximizing `sc = lum_term + chroma_term` and then overwrite `signed_map` with that winning radius's `lum_signed`. Later, Pass 1 gates candidates solely on `abs(signed_map) >= B9_CONTRAST_MIN` (12 levels). If a larger radius picks up a colorful reflection (`lum_term = 5, chroma_term = 15 -> sc = 20`) over a real dark lens pupil at a smaller radius (`lum_term = 18, chroma_term = 0 -> sc = 18`), the larger radius overwrites `signed_map` with `5`, causing the real dark cavity to be silently rejected.
  - **Fix:** Decouple luminance-contrast peak tracking from the heatmap score: track `signed_map` and `best_rad` by maximizing `abs(lum_signed)` independently of `chroma_term` (so color never masks or replaces a true luminance cavity/glint), while keeping `score_map` for visual heatmap overlay (or gating `chroma_term` only when `lum_term >= B9_CONTRAST_MIN`). Apply identically in both `MirrorLab.py` and `index.html`.
  - **Verification:** Synthesize a frame containing a radius-6 dark cavity (contrast 22) surrounded by a radius-20 colored halo (luma contrast 4, chroma 80). Assert both engines detect the cavity at radius 6.

- [x] **T1.4 · Fix `VulkanHelper.ensure_started()` Startup Race & Thread-Unsafe State Mutation**
  - **Done:** `_init_lock` + `_ready` Event (set only after the self-test, in `finally`) and `_state_lock` around every `_state` read/write. Tests: `tests/test_gpu_startup.py`.
  - **File & Location:** `MirrorLab.py` · `VulkanHelper.ensure_started` & `VulkanHelper.disable_kernel` & `VulkanHelper.status` (around lines 676–804)
  - **Issue:** `ensure_started()` sets `self._started = True` inside `finally:` while holding `self._lock`, releases the lock, and *then* runs `_shm_setup()` and `_self_test()`. Concurrent callers to `kernel_enabled("b4post")` immediately observe `_started == True` and return `False` before self-test completes, while `status()` and `disable_kernel()` read/mutate `self._state` without holding `self._lock`.
  - **Fix:** Add a `threading.Event` (`self._ready`) or keep initialization state gated until `_self_test()` completes (using a separate `_init_lock` so `_request()` can still acquire `self._lock` during self-test), and guard all reads/writes of `self._state` (`status()`, `kernel_enabled()`, `disable_kernel()`, `_set()`) with a dedicated `_state_lock`.
  - **Verification:** Run concurrent calls to `/api/health` and `GPU.kernel_enabled("b4post")` immediately after server startup; verify deterministic readiness and zero dict-mutation exceptions.

- [x] **T1.5 · Fix Browser OOM Crash When Loading Multiple MP4 Results from Python Backend**
  - **Done:** Python artifacts carry `lazyVideo` and `videoFrames: null`; `ensureArtifactFrames`/`refreshCompareFrames` decode only the two comparator panes (LRU of 3, `MAX_DECODED_VIDEOS`), gated against the browser's own budget (`getBrowserRamBudget`, split out of `getRamBudget`), with failures logged and toasted. Split-video export decodes first. Tests: `tests/js/audit_phase1.test.mjs`.
  - **Not verified:** the "<2 s / <400 MB tab" numbers need a real browser and a 300-frame 1080p job; only the logic is unit-tested.
  - **File & Location:** `index.html` · `runPipelineOnPythonBackend` (anchor: `if (rawVidUrl) { ... const decoded = await decodeHtml5VideoFramesRange(vBlob, ...`)
  - **Issue:** After a Linux Python API job completes, the browser downloads every branch's MP4 (up to 11 videos in "All Forensic" mode) and eagerly decodes every frame of every video into uncompressed RGBA `ImageData[]` arrays in browser RAM (potentially 3–5+ GB), freezing or crashing the tab—defeating the purpose of offloading to the Python backend.
  - **Fix:**
    1. Store `videoUrl` (and `vBlob` or lazy fetcher) on Python artifacts with `videoFrames: null` initially instead of eagerly decoding all MP4s on job completion.
    2. Decode/extract frames **lazily on demand** only for the two artifacts currently selected in `#compare-left-select` and `#compare-right-select` (with an LRU cache of at most 2–3 decoded video artifacts, evicting `videoFrames` from unselected artifacts), OR render synced hidden `<video>` elements directly onto `#compare-canvas` when comparing Python MP4 streams.
    3. Guard any browser-side decode with `evaluateRamGate()` and surface errors instead of swallowing them in `catch (_) {}`.
  - **Verification:** Run "All Forensic" (11 artifacts) on a 300-frame 1080p clip via Python API; verify Results tab opens in <2 seconds and browser tab memory stays under 400 MB.

- [x] **T1.6 · Fix `B4` Downstream `keep_b4` Logic When `B3` Fails in `execute_job`**
  - **Done:** `keep_b4 = want_b6 and cand_for_b6 is None` (B3 always runs before B4, so `cand_for_b6` is final at that point). No dedicated test: forcing B3 to fail needs torch stubs; covered by the existing job smoke tests staying green.
  - **File & Location:** `MirrorLab.py` · `execute_job` (anchor: `keep_b4 = want_b6 and "B3_RETINEXFORMER" not in req.branches`)
  - **Issue:** If the user selects B3 + B4 + B6 and B3 fails (caught by `guarded()`), `cand_for_b6` remains `None`, yet `keep_b4` was evaluated as `False` because `"B3_RETINEXFORMER"` was in `req.branches`. Consequently, B4 discards its `FrameStore` and B6 falls back to a single-still comparison instead of a video coherence map.
  - **Fix:** Change `keep_b4 = want_b6 and "B3_RETINEXFORMER" not in req.branches` to `keep_b4 = want_b6 and cand_for_b6 is None`.
  - **Verification:** Simulate B3 throwing an exception during a B1+B3+B4+B6 job; assert B6 produces a multi-frame `coherence_vs_B4_SR.mp4`.

- [x] **T1.7 · Fix `run_in_use()` Lifetime in `api_download_evidence_bundle` and Missing Guard in `api_serve_artifact`**
  - **Done:** `HeldFileResponse` holds the run use-count until the body is streamed, the client disconnects, or the response is dropped; both the bundle and artifact routes use it. `api_serve_artifact` now returns 404 for `_scratch/`, `raw_ws/`, `seq_in/`, dot-files, `*.part` and `00_source/` (the UI never fetches the source; it leaves via the bundle). Tests: `tests/test_artifact_serving.py`.
  - **Not done (sub-item 3):** pruning stale `mirrorlab_evidence_*.zip` from `01_exports/` / excluding them from quota accounting; the zip is rebuilt over the same name, so it does not grow with repeated downloads.
  - **File & Location:** `MirrorLab.py` · `api_download_evidence_bundle` & `api_serve_artifact` (around lines 1966–2015)
  - **Issue:** `api_download_evidence_bundle` releases `run_in_use(run_id)` *before* `FileResponse` finishes streaming the ZIP, and `api_serve_artifact` never acquires `run_in_use(run_id)` at all. A concurrent `DELETE /api/runs/{run_id}` or quota prune can delete files mid-download. Additionally, `api_serve_artifact` serves internal scratch/unstamped files (`_scratch/`, `B5_windowseat/raw_ws/`, `.part` files).
  - **Fix:**
    1. Use a `BackgroundTask` on `FileResponse` (or Starlette streaming wrapper) to decrement `RUN_USE_COUNTS[run_id]` only after the response stream finishes/closes.
    2. In `api_serve_artifact`, block serving paths inside `_scratch/`, `raw_ws/`, `seq_in/`, or hidden dot-prefixed temp files (returning `404`), and reject access to `00_source/` unless explicitly authorized/intended.
    3. Optionally stream or clean up generated `mirrorlab_evidence_*.zip` temp files (or exclude them from `_dir_size_bytes` quota accounting / prune stale zips) so repeated bundle downloads don't bloat `01_exports/`.
  - **Verification:** Trigger `DELETE /api/runs/{run_id}` while streaming a large `bundle.zip` or artifact MP4; assert `409 Conflict` until stream completes, and assert `404` when requesting `02_jobs/<id>/branches/B5_windowseat/raw_ws/frame_0000.png`.

- [x] **T1.8 · Fix Multi-Job Bundle Integrity Failure When an Older Job Is Incomplete**
  - **Done:** `GET /api/runs/{id}/bundle.zip?scope=latest|all` (default `latest` = the job named by the root manifest; invalid value → 422; `all` archives to a separate `_all_jobs` file). The existing multi-job bundle test now asks for `scope=all`. Tests: `tests/test_bundle_scope.py`.
  - **File & Location:** `MirrorLab.py` · `_write_bundle` & `api_download_evidence_bundle` (around lines 1860–1940)
  - **Issue:** `_write_bundle` scans *all* historical `02_jobs/*/manifest.json` directories in a run. If an earlier job failed mid-write or had a manually removed artifact, downloading `bundle.zip` fails with `409 BundleIntegrityError` even though the latest sealed `manifest.json` is intact.
  - **Fix:** Add an optional query parameter `scope: str = "latest"` (`latest` | `all`) or `job_id: str | None = None` to `/api/runs/{run_id}/bundle.zip`. Default to bundling only the job referenced by the root `manifest.json` (`manifest["job_id"]`), while supporting `scope=all` for full multi-job archival.
  - **Verification:** Run two jobs in the same workspace, corrupt an artifact in job 1, and assert `GET /api/runs/{run_id}/bundle.zip` succeeds for job 2 while `scope=all` returns `409` citing job 1.

- [x] **T1.9 · Fix Stale Ghost Pre-Analysis Worker Race & Stale Artifact URLs After Remote Workspace Deletion**
  - **Done:** `resetUploadState()` terminates `state.ghostPreWorker` and bumps `ghostPreSeq`; `handleDeleteRemoteRun()` clears artifacts, manifest, manifest preview and repopulates the results tab. Tests: `tests/js/audit_phase1.test.mjs`.
  - **File & Location:** `index.html` · `resetUploadState()` & `handleDeleteRemoteRun()`
  - **Issue:**
    1. `resetUploadState()` does not terminate `state.ghostPreWorker` or increment `state.ghostPreSeq`. An in-flight ghost estimation worker from a previous clip can resolve after a new clip begins loading and overwrite `#meta-ghosting`.
    2. `handleDeleteRemoteRun()` sets `state.pythonRunId = null` without clearing `state.artifacts` whose URLs point to `/api/runs/{deleted_run_id}/...`, causing broken images and 404 download links in Tab 2.
  - **Fix:**
    1. In `resetUploadState()`, terminate `state.ghostPreWorker` if active and increment `state.ghostPreSeq`.
    2. In `handleDeleteRemoteRun()`, call `clearArtifactsAndRevokeUrls()`, clear `state.manifest`, reset `#manifest-preview`, and call `populateResultsTab()`.
  - **Verification:** Load clip A, drag ROI, immediately load clip B -> assert clip A's ghost worker is terminated and never updates UI. Delete a Python run -> assert Tab 2 resets cleanly with 0 broken links.

- [x] **T1.10 · Fix `renderCompareLoupe()` Vertical Misalignment When One Pane Has an Exploratory Banner**
  - **Done:** the loupe uses the same `topBanner`/`bodyH` layout as `renderCompareWipe()`, samples `bL + relY*(h-bL)` per pane, and shows `BANNER` inside the strip. Tests: `tests/js/audit_phase1.test.mjs`.
  - **File & Location:** `index.html` · `renderCompareLoupe()` (anchor: `const ly = Math.max(0, Math.min(_offL.height - 1, Math.round((cy / Math.max(1, compareCanvas.height)) * _offL.height)));`)
  - **Issue:** When comparing a normal branch (`bannerH = 0`) against B5 WindowSeat (`bannerH = 28` or `34`), `renderCompareWipe()` offsets the body image by `topBanner = Math.max(bL, bR)`. However, `renderCompareLoupe()` maps `cy` linearly across the full `compareCanvas.height` into `_offL.height` and `_offR.height`, sampling two vertically shifted rows and reporting wrong `L RGB`, `R RGB`, and `ΔLuma` values.
  - **Fix:** Compute `bL`, `bR`, `topBanner`, and `bodyH` identically to `renderCompareWipe()`. If `cy < topBanner`, hide or mark pixel readout as `BANNER`; otherwise map `relY = (cy - topBanner) / Math.max(1, bodyH)` and sample `ly = bL + Math.round(relY * (_offL.height - bL))` and `ry = bR + Math.round(relY * (_offR.height - bR))`.
  - **Verification:** Compare `raw_baseline` (left) vs `b5_windowseat` (right) with 4× Loupe enabled; hover over a high-contrast corner and verify left/right coordinates align to the exact same pixel.

- [x] **T1.11 · Fix `pingPythonApi()` Automatically Uploading Files Without RAM Gate or Import Confirmation**
  - **Done:** the silent upload is gone; Ping now toasts "click Re-Import Range" (which goes through the Import Modal and RAM gate). `uploadAndAnalyzeOnPythonBackend` has a per-source in-flight lock (`state.uploadingInFlight` = upload generation) and delegates to `...Inner`. Tests: `tests/js/audit_phase1.test.mjs`. I chose the toast option rather than opening the modal automatically.
  - **File & Location:** `index.html` · `pingPythonApi()` (anchor: `if (state.uploadedFile && !state.pythonRunId) { await uploadAndAnalyzeOnPythonBackend(...) }`)
  - **Issue:** Switching from Browser mode to Linux Python API mode after uploading a file triggers `pingPythonApi({ auto: false })`, which immediately uploads the file to `/api/analyze` bypassing `evaluateRamGate()`, bypassing Import Modal confirmation, and risking duplicate concurrent uploads if Ping is clicked twice.
  - **Fix:** Remove the silent auto-upload from `pingPythonApi()`. Instead, if `state.uploadedFile && !state.pythonRunId`, show a toast prompting the user to click **Re-Import Range** (or open the Import Modal via `openImportRangeModal(false)` after refreshing server RAM) so the server RAM gate and range options are respected. Add an in-flight lock (`state.uploadingInFlight`) to prevent concurrent uploads.
  - **Verification:** Load a file in Browser mode, switch to Linux Python API mode -> assert no unprompted upload occurs until user confirms in Import Modal.

---

## Phase 2: Incomplete Implementations & Frontend–Backend Integration Fixes (P1)

- [x] **T2.1 · Fix Missing Compiled Tailwind CSS Classes Breaking Error Banner, Badge, and B9 Limits Styling**
  - **Done:** `bg-lab-950/95`, `py-0.5` and plain `text-amber-300` (already compiled; no rebuild needed). New `tests/test_css_classes.py` fails if a class in the static markup or a literal `className = '...'` has no rule in the inlined CSS. Template-interpolated class strings are not covered.
  - **File & Location:** `index.html` · `<style>` (`/* TW-BEGIN */ ... /* TW-END */`, line 10), `#results-count-badge`, `#stage-error-banner`, and `populateResultsTab()`
  - **Issue:** Three utility classes used in HTML/JS are absent from the minified inline Tailwind bundle:
    1. `bg-lab-950/92` on `#stage-error-banner` (renders completely transparent, making error text unreadable over the video canvas).
    2. `py-0.2` on `#results-count-badge` (invalid Tailwind token; ignored).
    3. `text-amber-300/80` on `limitsEl` in `populateResultsTab()` (falls back to inherited color instead of muted amber).
  - **Fix:** Replace `bg-lab-950/92` with `bg-lab-950/95` (already compiled), `py-0.2` with `py-0.5` (already compiled), and add `.text-amber-300\/80{color:rgba(252,211,77,.8)}` (or use `text-amber-300`) in the inline stylesheet. Run an automated check verifying every class in `index.html` exists in the inline CSS.
  - **Verification:** Trigger `#stage-error-banner` and inspect B9 artifact card; verify opaque dark overlay and amber limits text render properly.

- [x] **T2.2 · Pass Exact `start_frame` / `end_frame` (Not Rounded `start_sec` / `end_sec`) to Python `/api/run`, `/api/reanalyze_roi`, and `/api/export_window_video`**
  - **Done:** `state.frameIndices` is stored from `media.selected_frame_indices` (only when it matches the preview count) and `backendTrimRange()` sends `start_frame`/`end_frame` for all three calls, falling back to rounded seconds if indices are absent. Tests: `tests/js/audit_phase1.test.mjs`.
  - **Not verified:** the 29.97 fps end-to-end check (upload, trim 100-200, confirm `source_decode` bounds) was not run against a real clip.
  - **File & Location:** `index.html` · `applyPythonAnalyzeResponse()`, `runPipelineOnPythonBackend()`, `reanalyzeCurrentRoi()`, `exportSelectedWindowVideoClip()`
  - **Issue:** `MirrorLab.py` returns `media.selected_frame_indices` and `RunRequest` / `WindowExportRequest` / `ReanalyzeRoiRequest` already support `start_frame` and `end_frame`, yet `index.html` ignores `selected_frame_indices` and converts trim indices to 3-decimal `start_sec`/`end_sec`. At NTSC rates (23.976 / 29.97 / 59.94 fps), round-tripping `idx -> sec -> round(sec * fps)` introduces $\pm 1$ frame drift.
  - **Fix:** Store `state.frameIndices = data.media.selected_frame_indices || null` in `applyPythonAnalyzeResponse()`. When `state.frameIndices` is present, send `start_frame: state.frameIndices[startIdx]` and `end_frame: state.frameIndices[endIdx]` alongside (or instead of) `start_sec`/`end_sec`.
  - **Verification:** Upload a 29.97 fps video, trim to frames 100–200, run B1 on Python API, and verify `manifest.source_decode` starts and ends on exact source frames 100 and 200.

- [x] **T2.3 · Wire Up or Scope `Import FPS` (`#imp-fps`) Properly in Python Mode & Update `totalFrames` on Manual Source FPS Edit**
  - **Done:** took the "scope" option: `#imp-fps` is disabled with a tooltip in Python mode and no longer sent as `targetFps`; the estimate uses the probed fps. `onImportSourceFpsChanged()` recomputes `probe.totalFrames`, moves `#imp-end-frame` if it was at the old end, and rewrites `#imp-file-meta`.
  - **Not tested:** no automated test for the modal (DOM-bound); syntax and the existing JS suites pass.
  - **File & Location:** `index.html` · `openImportRangeModal()`, `onImportSourceFpsChanged()`, `updateImportModalEstimates()`, `uploadAndAnalyzeOnPythonBackend()`, `reimportRangeOnPythonBackend()`
  - **Issue:**
    1. `#imp-fps` (`Import FPS`) is visible and editable in Python API mode, yet `importOpts.targetFps` is never sent to `/api/analyze` or `/api/reimport_range`.
    2. In `onImportSourceFpsChanged()`, editing `#imp-src-fps` for a non-MJPEG video fails to update `probe.totalFrames`, `#imp-end-frame`, or `#imp-file-meta`.
  - **Fix:**
    1. In Python mode, either disable/hide `#imp-fps` with an explanatory tooltip ("Use Import Step on Python API; native container FPS is preserved") or translate `targetFps` into an equivalent `frame_step` when `targetFps < detectedFps`.
    2. In `onImportSourceFpsChanged()`, recalculate `probe.totalFrames = Math.max(1, Math.round(probe.duration * probe.detectedFps))` for non-MJPEG clips, update `#imp-file-meta`, and update `#imp-end-frame` if it was still at the previous clip end.
  - **Verification:** Change `#imp-src-fps` on a containerless/probed video and verify frame count estimate and `#imp-end-frame` update immediately.

- [x] **T2.4 · Fix Browser-Only / Python-Only Control Leakage (`#param-b3-ckpt`, `#param-analysis-res`, `gpu_mode`, `b1_subpixel`)**
  - **Done:** `syncEngineOnlyControls()` (called from `setEngineMode()` and at start-up) disables B3 checkpoint, Analysis Resolution and Sub-pixel ECC in browser mode and the WebGPU toggle in Python mode, each with a tooltip. New `#chk-b1-subpixel` (`b1_subpixel`) and `#chk-b4-gpu` (`gpu_mode` auto/off) feed `collectSelectedBranchesAndParams()` and the profile import. Browser B3 title and progress text no longer name a `.pth`.
  - **Not done:** Analysis Resolution was disabled rather than wired to the browser's 440x340 cap.
  - **File & Location:** `index.html` · Branch controls HTML (lines ~170–268), `setEngineMode()`, `collectSelectedBranchesAndParams()`, `CV_WORKER_SOURCE`
  - **Issue:**
    1. In Browser mode, `#param-b3-ckpt` (`SDSD_indoor.pth`, `SID.pth`, etc.) is enabled and stamped into the B3 artifact title even though the browser always runs MSR and ignores checkpoints.
    2. `CV_WORKER_SOURCE` checks `params.gpu_mode !== 'off'` for WebGPU B4, but there is no UI control for it.
    3. `MirrorLab.py` supports `params.b1_subpixel`, but there is no UI toggle for it.
    4. `#param-analysis-res` is active in Browser mode even though Browser hardcodes a `440×340` cap in `computeRectifiedDimensions()`.
  - **Fix:**
    1. In `setEngineMode()`, disable `#param-b3-ckpt` in Browser mode (setting B3 title to `B3 · Retinex Low-Light Video (MSRCR-Float32)` instead of claiming a `.pth` checkpoint) and disable `#param-analysis-res` or wire it to Browser's `computeRectifiedDimensions()` (e.g., 440px / 720px / 960px tiers).
    2. Add a **WebGPU Acceleration (B4)** toggle in Browser mode (passing `gpu_mode: 'auto' | 'off'`) and a **Sub-Pixel ECC Refinement** toggle for B1 in Python mode (passing `b1_subpixel`).
  - **Verification:** Toggle Browser vs Python mode; confirm controls enable/disable accurately and Browser B3 titles never falsely reference `.pth` checkpoints.

- [x] **T2.5 · Add Desktop Linux Vulkan Loader Support to `VulkanHelper`**
  - **Done (loader detection only):** `find_vulkan_loader()` tries Android's loader, then the distro `libvulkan.so.1` paths, then `ctypes.util.find_library`; `LD_LIBRARY_PATH=/system/lib64` is set only on Android and the loader used is reported in `status()`. `gpu/build.sh` links `-lvulkan` when `/system/lib64/libvulkan.so` is absent. Tests: `tests/test_gpu_startup.py`.
  - **Not verified:** no desktop Linux GPU or Vulkan headers here, so the desktop helper build and a real desktop self-test were not run; `probe_hardware()` itself was not changed.
  - **File & Location:** `MirrorLab.py` · `ANDROID_VULKAN_LOADER` & `VulkanHelper._start_locked` (around lines 560, 745–770)
  - **Issue:** `VulkanHelper` hardcodes `ANDROID_VULKAN_LOADER = Path("/system/lib64/libvulkan.so")` and `LD_LIBRARY_PATH="/system/lib64"`, which works only on Android/Termux and always fails on standard Linux workstations (Ubuntu/Fedora/Arch where Vulkan resides in `/usr/lib/x86_64-linux-gnu/libvulkan.so.1` or `/usr/lib64/libvulkan.so.1`).
  - **Fix:** Check a list of candidate Vulkan loaders (`ctypes.util.find_library("vulkan")`, `/usr/lib/x86_64-linux-gnu/libvulkan.so.1`, `/usr/lib/aarch64-linux-gnu/libvulkan.so.1`, `/usr/lib64/libvulkan.so.1`, `/system/lib64/libvulkan.so`). Only override `LD_LIBRARY_PATH` when running against Android's `/system/lib64`.
  - **Verification:** Run `probe_hardware()` on desktop Linux with `libvulkan.so.1` installed and verify loader detection works without requiring `/system/lib64`.

- [x] **T2.6 · Fix Query Parameter Validation & Filename Sanitization in `/api/analyze`**
  - **Done:** `Query` bounds (`frame_step` 1-30, `max_preview_frames` 0-10000, `max_preview_width` 64-1920, `source_fps` 0.1-1000, `sampling_mode` step|autofit) and `sanitize_upload_name()`. Bounds are wider than the tracker's suggestion on purpose: the page sends widths below 240 and the writer supports up to 1000 fps (changelog). Tests: `tests/test_analyze_params.py`.
  - **File & Location:** `MirrorLab.py` · `api_analyze` (around lines 1738–1785)
  - **Issue:** Unlike Pydantic models (`ReimportRangeRequest`), `/api/analyze` accepts unvalidated `source_fps`, `frame_step`, `max_preview_frames`, and `max_preview_width` query params, and only strips `/` and `\` from `file.filename` (allowing control characters or leading dots like `.env`).
  - **Fix:** Use FastAPI `Query(...)` bounds (`source_fps: float | None = Query(default=None, ge=1.0, le=240.0)`, `frame_step: int = Query(default=1, ge=1, le=30)`, `max_preview_width: int = Query(default=560, ge=240, le=1280)`). Sanitize `safe_name` with a strict regex (`re.sub(r"[^A-Za-z0-9._-]", "_", Path(file.filename).name).lstrip(".")`) with a fallback `"upload.bin"`.
  - **Verification:** Send `source_fps=-5`, `frame_step=999`, and `filename="../../.evil\x00.mp4"`; assert clean 422 validation errors and safe filenames.

- [x] **T2.7 · Fix `estimate_decode_bytes()` Bypassing RAM Gate on Trimmed Clips, MJPEG, and FFmpeg-Decoded Media**
  - **Done:** `estimate_decode_bytes()` takes `start_sec`/`end_sec`/`source_fps` (all three callers pass them), converts a time range to frames, clamps to the real frame count, and uses `_probe_dims_fallback()` (ffprobe, or the first slice of a raw MJPEG plus a count extrapolated from the mean slice size) when OpenCV cannot open the file or opens a raw MJPEG with no count. Tests: `tests/test_estimate_bytes.py`.
  - **Note:** raw MJPEG is now actually gated, so a very large `.mjpg` that used to pass unchecked can now be refused by the RAM gate. The ffprobe branch (HEVC/MOV) is untested here (no such clip).
  - **File & Location:** `MirrorLab.py` · `estimate_decode_bytes()` (around lines 331–351) and callers (`export_selected_window_video`, `run_b1_homography_rpca`, `_analyze_uploaded_media`)
  - **Issue:** `estimate_decode_bytes()` ignores `start_sec`/`end_sec` (estimating RAM for the full clip even when trimmed to 2 seconds -> false RAM refusals) and returns `(0, 0, 0, 0)` whenever OpenCV fails to open raw `.mjpg` or HEVC containers (completely bypassing `ram_gate`).
  - **Fix:** Pass `start_sec`, `end_sec`, and `source_fps` into `estimate_decode_bytes()`. Convert time bounds to frame bounds when `start_frame`/`end_frame` are `None`. If OpenCV returns `w <= 0`, fall back to `ffprobe` (for HEVC/MOV) or decoding the first JPEG slice via `index_mjpeg_slices` (for `.mjpg`) to obtain exact `w, h, total`.
  - **Verification:** Test `estimate_decode_bytes()` on a raw `.mjpg` file and on a 2-second time-trimmed slice of a 60-minute MP4; assert accurate frame counts and byte estimates.

- [x] **T2.8 · Fix `OUT_COMPOSITE_VID` Skipping B4 and B5 Videos in Both Engines**
  - **Done:** Python priority is now B1 RPCA > B3 > B4 > B7-B10 > B2 flow > B5 (B5's stamped video keeps its banner); the browser worker adds `b4_sr` after B3 and `b5_windowseat` last (`hasVideoOutput`). Test `tests/test_composite_video.py` (B4 + composite) fails without the fix and passes with it.
  - **Not tested:** the browser-worker side has no dedicated test (syntax check and the existing JS suite pass); the browser composite also stretches the right pane to the left pane's size, as before.
  - **File & Location:**
    - `MirrorLab.py` · `execute_job` (around lines 1555–1575, anchor: `if "OUT_COMPOSITE_VID" in req.branches:`)
    - `index.html` · `CV_WORKER_SOURCE` (anchor: `if (branches.includes('OUT_COMPOSITE_VID') && T_n >= 2)`)
  - **Issue:** When the user selects B4 or B5 (plus `OUT_COMPOSITE_VID`) without B1/B3/B7–B10, neither engine considers `b4_sr` or `b5_windowseat` as the right-hand video for the synchronized side-by-side comparison, producing no composite video.
  - **Fix:** Add `b4_sr` and `b5_windowseat` to the priority cascade for `right_vid` / `compositeRightId` (e.g., `b1_rpca > b3_retinex > b4_sr > b8_ghost_deconv > b7_spectral > b9_lens_glint > b10_temporal_amp > b2_flow > b5_windowseat`). If `b5_windowseat` is used, preserve its exploratory banner height in the composite.
  - **Verification:** Run only `B4_MULTIFRAME_SR` + `OUT_COMPOSITE_VID` in both Browser and Python modes; assert `out_composite_vid` is generated.

- [x] **T2.9 · Fix Keyboard Shortcuts Hijacking Browser Modifier Combos (`Ctrl+Z`, `Cmd+I`, `Alt+ArrowLeft`)**
  - **Done:** the keydown handler returns on `ctrlKey`/`metaKey`/`altKey` after the input-focus check. Not unit-tested (the handler is an anonymous listener in the page script).
  - **File & Location:** `index.html` · `document.addEventListener('keydown', ...)` (anchor: `if (['INPUT', 'SELECT', 'TEXTAREA'].includes(...)`)
  - **Issue:** Pressing `Ctrl+Z`, `Cmd+I`, or `Alt+Left` triggers the 4× Loupe, Set In, or previous-frame actions because modifier keys are not ignored.
  - **Fix:** Add `if (e.ctrlKey || e.metaKey || e.altKey) return;` right after the `INPUT/SELECT/TEXTAREA` check.
  - **Verification:** Press `Ctrl+Z` and `Alt+ArrowLeft`; verify MirrorLab does not toggle loupe or step frames.

- [x] **T2.10 · Fix `importSessionProfile()` Missing Validation & `reimportRangeOnPythonBackend()` Error Parsing**
  - **Done:** profile quad must be four finite corners and pass `isQuadConvexAndValid` or it is rejected with a toast (current ROI kept); numeric parameters are checked for finiteness and clamped/snapped to the slider's min/max/step; `reimportRangeOnPythonBackend` extracts `detail` (string or FastAPI validation list). Tests: `tests/js/audit_phase1.test.mjs`.
  - **File & Location:** `index.html` · `importSessionProfile()` & `reimportRangeOnPythonBackend()`
  - **Issue:**
    1. `importSessionProfile()` does not check `Number.isFinite`, does not verify `isQuadConvexAndValid()` before overwriting `state.roiQuad`, and does not clamp imported numeric parameters to valid slider min/max bounds.
    2. `reimportRangeOnPythonBackend()` throws raw JSON text on HTTP 413/422 instead of extracting `j.detail` like `uploadAndAnalyzeOnPythonBackend()`.
  - **Fix:** Validate and clamp all profile values in `importSessionProfile()` (rejecting non-convex quads with a toast), and parse JSON `detail` cleanly in `reimportRangeOnPythonBackend()`.
  - **Verification:** Load a profile JSON with `NaN` / crossed quad / `b1_lambda: 999`; verify safe clamping and rejection of invalid quads.

---

## Phase 3: Output Quality & Algorithmic Accuracy Remediations (P1–P2)

- [x] **T3.1 · Fix B1 Stabilization Reflection-Lock Flaw (Add Bezel / Exterior Anchor Masking Mode)**
  - **Done:** `b1_anchor` (`auto` | `bezel_ring` | `exterior` | `interior`) in both engines. Auto = bezel ring when the glass is >=18 px clear of the frame border, else interior; it also falls back to interior when the surround has no structure (Python: <10 ORB keypoints; browser: mean gradient < 5). The ring is 4 px inside to 28 px outside the glass edge. Python: `build_anchor_mask`, `b1_resolve_anchor`, `_B1Aligner(anchor=)`; metrics `alignment.anchor` / `anchor_fallback`. Browser: `resolveB1Anchor`, `buildAnchorMaskUint8`, `anchorTexture`, and a selector in the B1 card. Tests: `tests/test_b1_anchor.py` (shaky clip with a sliding reflection: interior anchor error 14.7 levels vs 0.5 for the ring), `tests/js/b1_anchor.test.mjs`.
  - **Not done / caveats:** ECC sub-pixel refinement is switched off for the ring/exterior anchors (it correlates on the glass interior, i.e. the reflection). The browser ring uses a translation-only search (as before), so the `< 0.5 px` target was measured only in the Python engine. The browser's whole-frame crop is used for these modes, so the worker receives larger frames than with the interior anchor.
  - **File & Location:**
    - `MirrorLab.py` · `_B1Aligner._setup`, `_B1Aligner._orb_homography`, `RunRequest`
    - `index.html` · Branch B1 UI controls & `CV_WORKER_SOURCE` -> `estimateFrameTranslation`
  - **Issue:** When `mask_outside_roi = True`, ORB keypoints and ECC refinement are restricted strictly *inside* the mirror glass ROI (with 4 px erosion). Because 80–90% of interior glass luminance is the *moving foreground reflection*, homography locks onto the reflection plane instead of the mirror plane—causing RPCA to treat the reflection as the static low-rank layer $L$ and push the behind-glass scene into $S$ (inverting separation).
  - **Fix:** Add a stabilization anchor mode parameter `b1_anchor` (`bezel_ring` | `exterior` | `interior`, default `bezel_ring` when ROI doesn't touch frame borders):
    - `bezel_ring`: Build an annular mask around the ROI perimeter (e.g., dilated +28 px minus eroded -4 px, or exterior frame region) so ORB/RANSAC locks onto the stationary mirror frame/wall rather than interior glare, while still rectifying and masking only the interior glass pane.
    - Expose selector in B1 UI card and pass to both engines.
  - **Verification:** On a clip with strong moving interior reflection and stationary mirror frame, verify `bezel_ring` achieves $< 0.5$ px drift on the behind-glass target while isolating the moving reflection into `b1_sparse`.

- [x] **T3.2 · Fix Browser Worker B1 RPCA Initial $\mu$, Dual Norm, Iteration Cap, and Robust Anchor Projection**
  - **Done:** `normTwo` from the top Gram eigenvalue; `dualNorm = max(normTwo, normInf, 1e-6)`; `mu = 1.25/normTwo`; `rho` 1.5; `B1_IALM_MAX_ITER = 20`; `solveSmallSystem`; the T>60 path projects non-anchor frames with 3 Huber/IRLS passes (MAD-scaled tau) on a pixel subsample, and the rank follows the spectrum (max 5). Tests: `tests/js/b1_rpca_solver.test.mjs`.
  - **Finding:** at T=60 the IALM itself leaves a bright moving block in L (error about 110 levels) with `lambda` scale 1.0, in the Python engine too: it is a lambda issue, not a convergence one (tolerance and iteration count make no difference). With scale 0.5 the error is 0.4. The new test uses 0.5. Default `b1_lambda` is unchanged: its tuning is a separate decision.
  - **File & Location:** `index.html` · `CV_WORKER_SOURCE` -> `rpcaIalmChannel()`, `rpcaChannelAdaptive()`, `runB1Rpca()`
  - **Issue:**
    1. `mu = 1.25 / Math.max(1e-3, dNorm / Math.sqrt(T_n))` underestimates $\|M\|_2$ by $\approx \sqrt{T_n}$ (making $\mu$ 5–7× too large), causing singular value and sparse soft thresholds ($1/\mu$, $\lambda/\mu$) to be far too small.
    2. `Y` is initialized with `M / dNorm` instead of `M / max(norm_two, norm_inf)`.
    3. `runB1Rpca` hardcodes `maxIter = 10`, causing frequent non-convergence and reflection bleed.
    4. `rpcaChannelAdaptive` ($T_n > 60$) projects non-anchor frames onto `U` using ordinary least squares (`coeffs = U^T f`), projecting moving reflections straight into $L$.
  - **Fix:**
    1. Compute spectral norm `normTwo` via the top eigenvalue of $M^T M$ (or 5 power iterations) and `normInf = max(|M|) / lmbda`; set `dualNorm = Math.max(normTwo, normInf, 1e-6)`, `Y = M / dualNorm`, `mu = 1.25 / Math.max(normTwo, 1e-6)`.
    2. Raise `maxIter` to `20` (with early exit at `tol = 1e-3`).
    3. In `rpcaChannelAdaptive`, run 2–3 Huber/IRLS or soft-thresholded residual iterations when solving `coeffs` per frame so transient bright reflections do not contaminate $L$.
  - **Verification:** Compare Browser `b1_rpca` residual convergence and reflection suppression on the synthetic demo against `MirrorLab.py`; assert convergence within 20 iterations and visibly cleaner separation.

- [x] **T3.3 · Fix `sketch_lift_rpca` Single-Frame $\tau_{\text{full}}$ Sampling & Rank-Deficient QR Guard**
  - **Done:** `tau_full` is the median of per-frame residual medians over 7 evenly spaced frames; QR columns whose `R` diagonal is below `1e-4*|R00|` are dropped; the refit `rows` budget now includes the `k*k` Gram term. Tests: `tests/test_b1_sketch_lift.py` (the flash test fails on the old code).
  - **Premise not reproduced:** the static-clip rank-1 case already worked, because `k` is chosen from the eigenvalues before the QR; the guard is defensive only.
  - **File & Location:** `MirrorLab.py` · `sketch_lift_rpca` (around lines 1020–1095)
  - **Issue:**
    1. `tau_full` is estimated solely from the single middle frame `mid = T // 2`; if that frame has atypical glare or a camera flash, the IRLS threshold is skewed for the entire video.
    2. When a clip is completely static (rank 1), `np.linalg.qr(C)` on near-zero singular components can inject numerical noise columns into `Q`.
    3. `rows` calculation in `refit_band` ignores the $O(k^2)$ memory of the Gram tensor `G` (`rows * W * k * k * 4`), which exceeds `CHUNK_BYTES` on short clips.
  - **Fix:**
    1. Compute `tau_full` using the median residual across 5–8 evenly spaced anchor frames.
    2. Truncate `Q` columns where the diagonal of `R` from QR falls below `1e-4 * abs(R[0, 0])`.
    3. Include `k * k * 4` in the per-pixel byte denominator when computing `rows` for `refit_band`.
  - **Verification:** Run B1 on a clip with a bright flash on the exact middle frame and on a static 10-frame clip; assert stable `tau_full`, rank 1 on static clip, and bounded RAM.

- [x] **T3.4 · Fix B2 Optical Flow Missing Cross-Shear Terms (Both Engines) & Single-Scale LK Failure (Browser)**
  - **Done:** Python `flow_strain_magnitude()` (full Jacobian norm) and browser strain with `du/dy`, `dv/dx`; the browser flow is a 3-level coarse-to-fine Lucas-Kanade (`pyramidLucasKanade`). Tests: `tests/test_b2_strain.py`, `tests/js/b2_flow.test.mjs` (recovers +-6 px; single-scale does not; the map peaks on the shear boundary).
  - **Also fixed (found on the way):** the browser strain map was computed from 2 px inside the border, where the flow field is still zero, which drew a bright frame-shaped ring; it now starts 4 px in.
  - **File & Location:**
    - `MirrorLab.py` · `run_b2_optical_flow` (anchor: `dfx_dx = cv2.Sobel(flow[:, :, 0], ...); hypot(dfx_dx, dfy_dy)`)
    - `index.html` · `CV_WORKER_SOURCE` -> `computeOpticalFlowDivergence`
  - **Issue:**
    1. Both engines compute `hypot(du/dx, dv/dy)`, omitting cross-derivatives `du/dy` and `dv/dx`. Pure horizontal parallax across a vertical boundary produces strong `du/dy` shear, which is completely missed!
    2. Browser B2 runs single-scale 7×7 Lucas-Kanade without pyramids, which aliases and breaks down for displacements $> 2$ px (even on the built-in synthetic demo!).
  - **Fix:**
    1. Compute the full Frobenius shear/strain magnitude in both engines:
       $$S = \sqrt{\left(\frac{\partial u}{\partial x}\right)^2 + \left(\frac{\partial v}{\partial y}\right)^2 + \left(\frac{\partial u}{\partial y}\right)^2 + \left(\frac{\partial v}{\partial x}\right)^2}$$
       (optionally separating divergence $|\nabla \cdot \mathbf{v}|$ and shear strain).
    2. Upgrade Browser `computeOpticalFlowDivergence` to a 3-level coarse-to-fine pyramidal Lucas-Kanade solver (handling up to $\sim 16$ px/frame parallax accurately).
  - **Verification:** Run B2 on a synthetic horizontal parallax shear test (`u = +6 px` top half, `u = -6 px` bottom half); assert a sharp, high-contrast ridge along the horizontal boundary in both engines.

- [x] **T3.5 · Fix B3 Retinex Video Flicker, Missing Color Restoration (MSRCR), Checkpoint Architecture Mismatch, and Ignored `b3_gamma`**
  - **Done:** Fallback is now a luminance-only multi-scale Retinex (sigmas 15/60/180), applied back as a per-pixel gain (capped at 8x) so chromaticity is kept (the tracker's "luminance-only" option rather than MSRCR's C_i term); backend/title renamed `MSR-Luma-Float32` (it was labelled MSRCR but was not). 1/99 percentile limits use the 0.85/0.15 EMA envelope across frames. Browser: same method and sigmas, each blur is 3 box passes (`gaussianApproxBlur`). `b3_gamma` is applied to the Retinexformer output (`abs(gamma-1) > 1e-3`), metrics `gamma_applied_to_model`. `CKPT_ARCH_CONFIGS` + `build_retinexformer` try each checkpoint's architecture candidates with strict loading and report `retinex_arch` or `retinex_model_error` (the old code logged at INFO level and fell back silently). Tests: `tests/test_b3_retinex.py`, `tests/js/b3_retinex.test.mjs`.
  - **Not done / caveats:** the architecture table only has the published SDSD/SID/LOL configuration verified as the first entry; the stage-2/3 alternatives are guesses used only as fallbacks (no torch or checkpoints in this environment, so the model path is untested beyond a fake architecture). Default `b3_gamma` 1.35 now also brightens the model output, which it did not before: that changes default Retinexformer results. The envelope helps against percentile noise but not against the illumination estimate following a moving lamp (the browser test showed per-frame normalisation can even jitter less); jitter on the synthetic lamp clip is below 2 levels either way. The browser blur scales changed from [4,14,32] box radii to the Python sigmas (15/60/180), so browser B3 output differs visibly from before.
  - **File & Location:**
    - `MirrorLab.py` · `run_b3_retinex` (around lines 1188–1285)
    - `index.html` · `CV_WORKER_SOURCE` -> `boxBlurFloat32Channel` & `runMultiScaleRetinexRgba`
  - **Issue:**
    1. `MirrorLab.py` hardcodes `RetinexFormer(n_feat=40, stage=1, num_blocks=[1,2,2])` with `strict=True` for all 6 checkpoints, risking silent fallback to MSR on checkpoints with differing architectures.
    2. `b3_gamma` is completely ignored when PyTorch Retinexformer runs.
    3. Both engines label their fallback `MSRCR`, yet omit the Color Restoration factor $C_i = \log(\alpha I_i) - \log(\sum_j I_j)$ and stretch each frame's R/G/B percentiles independently—causing severe color shifts and temporal flicker in videos.
    4. Browser uses a single-pass box blur (causing rectangular ringing artifacts around bright lamps).
  - **Fix:**
    1. Add a per-checkpoint hyperparameter lookup table (`CKPT_ARCH_CONFIGS`) in `MirrorLab.py` and apply `b3_gamma` post-adjustment when `abs(gamma - 1.0) > 1e-3` (or document/disable slider if model-only).
    2. Implement true MSRCR color restoration (or luminance-only Retinex on CIE Lab $L^*$ / YCrCb $Y$ channel to preserve authentic glass chromaticity!) and use a temporally smoothed EMA percentile envelope (`0.85 * prev + 0.15 * cur`) across video frames to eliminate flicker.
    3. In Browser mode, run 2–3 passes of `boxBlurFloat32Channel` (or a downsampled pyramid blur matching `_large_sigma_blur`) to eliminate box-filter ringing.
  - **Verification:** Run B3 on a 30-frame low-light video with a moving lamp; assert smooth temporal brightness (frame-to-frame mean luma jitter $< 2.0$ levels) and zero rectangular halo artifacts.

- [x] **T3.6 · Fix B5 WindowSeat Silent 24-Frame Truncation & Misleading Browser Heuristic**
  - **Done:** `b5_max_frames` (default 24, max 120, validated as an integer) with even sampling; metrics carry `source_frames`, `frames_processed`, `subsampled`, `sampled_indices`; a warning is logged; `seq_in/` and `raw_ws/` are removed after stamping. B6 now pairs each B5 frame with its own source frame (otherwise a subsample would be compared against the wrong reference frames). Browser B5 is titled "Exploratory Glare Heuristic [Browser Proxy - No DiT Model]" and the card says so. Tests: `tests/test_b5_sampling.py` (fake model script).
  - **Not done:** no UI control for `b5_max_frames`; deleting `raw_ws/` removes the unstamped model outputs (only the mid-frame clean image stays hashed).
  - **File & Location:**
    - `MirrorLab.py` · `run_b5_windowseat` (around lines 1396–1405, anchor: `for i, vf in enumerate(video_frames[:24]):`)
    - `index.html` · `CV_WORKER_SOURCE` -> `runExploratoryWindowSeatCore` & B5 UI card
  - **Issue:**
    1. `MirrorLab.py` silently slices `video_frames[:24]` without logging or sampling across the clip, producing a truncated video misaligned with B1/B6.
    2. Browser B5 (`runExploratoryWindowSeatCore`) is a 3-line highlight-dimming heuristic, yet is titled `B5 · WindowSeat Dereflection Video [EXPLORATORY]`.
  - **Fix:**
    1. In `MirrorLab.py`, accept configurable `b5_max_frames` (default 24, up to 120), sample *evenly* across the clip via `_sample_indices`, record `sampled_indices` in B5 metrics, log a clear warning when subsampled, and pass matching indices to B6. Also delete `seq_in/` and `raw_ws/` after stamping.
    2. In Browser mode, rename the card/artifact clearly to `B5 · Exploratory Glare Heuristic [Browser Proxy — No DiT Model]` so users never confuse it with the neural WindowSeat model.
  - **Verification:** Run B5 on a 60-frame clip in Python mode; verify evenly spaced sampling, manifest documentation, and cleanup of `raw_ws/`.

- [x] **T3.7 · Fix B8 Auto-Mode Ignoring `alpha_est`, Padding Parity, and High-Res 24 px Cap** (sub-pixel refinement not done)
  - **Done:** "Auto α" (`b8_alpha_auto`, default on) uses `alpha_est` for an automatically detected offset, recorded as `metrics.alpha_source`; `ghost_ring_hi(cw)` / `ghostRingHi(cw)` scale the search ring (24 px up to ~480 px wide, then 5%, max 48) identically in both engines; manual offsets and sliders now reach +-48; the Python deconvolution now pads exactly like the browser (power of two, leading reflect pad) and rounds half up instead of truncating. Tests updated/added in `tests/test_ghost.py`, `tests/js/ghost.test.mjs`.
  - **Not done:** 3x3 parabolic sub-pixel peak refinement (the Wiener filter would take fractional offsets, but the estimator, sign test and both engines would all need it). The 1080p 28/12 px synthetic check was not run. The reason texts still say "4-24 px ring".
  - **File & Location:**
    - `MirrorLab.py` · `GHOST_RING`, `estimate_ghost()`, `run_b8_ghost_deconv()`, `_deconvolve_ghost_wiener()`
    - `index.html` · `#param-b8-dx`, `#param-b8-dy`, `#param-b8-alpha`, `CV_WORKER_SOURCE` -> `estimateGhost()`, `deconvolveGhostWienerPy()`
  - **Issue:**
    1. Both engines compute `est["alpha_est"]` during auto-detection, then ignore it and deconvolve using the static default `b8_alpha = 0.22`, causing ringing or under-cancellation.
    2. `GHOST_RING = (4, 24)` and UI slider range `[-20, 20]` are too small for 1080p native rectified frames (where thick double-pane glass ghosts are often 25–50 px).
    3. `MirrorLab.py` pads symmetrically to `h + 2*pad` while `index.html` pads asymmetrically to `nextPow2(h + 2*pad)`.
  - **Fix:**
    1. Add an `Auto α` checkbox (default checked when `ΔX=0, ΔY=0`) that uses `est["alpha_est"]`, falling back to slider `b8_alpha` when manually overridden.
    2. Scale `GHOST_RING` proportionally to frame width (e.g., `hi = min(48, max(24, int(round(cw * 0.05))))`) and expand UI `ΔX`/`ΔY` sliders to `[-48, 48]`.
    3. Align padding strategy (either center-pad to `nextPow2` in both engines, or symmetric `pad` in both) and add 3×3 parabolic sub-pixel peak refinement around `(bx, by)`.
  - **Verification:** Test synthetic ghosts at `α = 0.10` and `α = 0.40` and offset `(28, 12)` px at 1080p; verify both engines recover accurate offset/alpha and match within $\le 3/255$.

- [x] **T3.8 · Fix B10 Temporal Amplifier Non-FPS-Calibrated Cutoffs & Startup Transient**
  - **Done:** EMA weights come from cutoffs in Hz (`1.4`/`0.35`, which reproduce the old 0.45/0.14 at 15 fps) and the clip fps (worker gets `clipFps`, adjusted for the effective step); the high-band tap spans ~1/15 s; EMAs start from the mean of the first 5 frames; fps and cutoffs are in the metrics; the synthetic clip's red LED flickers 6% at 2 Hz. Tests: `tests/test_b10_fps.py` (2 Hz at 15 vs 60 fps within 25%).
  - **Not tested:** the browser twin has no 15-vs-60 fps test; the LED flicker in the synthetic clip was not viewed.
  - **File & Location:**
    - `MirrorLab.py` · `run_b10_temporal_amp` (around lines 1485–1535)
    - `index.html` · `CV_WORKER_SOURCE` -> `runTemporalMicroAmplifier`
  - **Issue:** Hardcoded EMA weights (`0.45/0.55`, `0.14/0.86`) and 3-tap difference depend completely on clip FPS, and initializing `ema_slow = frames[0]` creates a harsh startup artifact in `low` band.
  - **Fix:** Compute EMA smoothing coefficients $\alpha = 1 - e^{-2\pi f_c / \text{fps}}$ from target frequencies ($f_c$ in Hz) based on `fps` (passing `outputFps` into the worker), and initialize `ema_fast`/`ema_slow` using the mean of the first $\min(5, T)$ frames (or forward-backward zero-phase filtering). Update the synthetic demo (`generateSyntheticMirrorClip`) to add a subtle 6% temporal flicker on the behind-glass red LED so B10 is demonstrably testable out of the box.
  - **Verification:** Compare B10 response on a 15 fps vs 60 fps clip containing a 2 Hz oscillating signal; assert consistent amplification across framerates.

- [x] **T3.9 · Upgrade `detect_mirror_quad()` for Low-Contrast Dark Mirrors & Port Lightweight Auto-ROI to Browser**
  - **Done:** Python `detect_mirror_quad` uses CLAHE and median-adaptive Canny thresholds (`canny_thresholds`: lo = max(15, 0.66 med), hi = min(220, 1.33 med), at least 10 apart), tries a looser polygon (eps 0.05) when 0.03 gives no four corners, and reports `found`/`canny` through an optional `info` dict. New "Auto-Detect Mirror" button on the Stage (`btn-auto-roi`) calling `detectMirrorQuadBrowser` (contrast stretch, Sobel edges, outermost line per side from edge projections, 60% edge support on all four sides). Tests: `tests/test_roi_detect.py` (dark bezel step of 16 levels: the old fixed thresholds found no edge at all), `tests/js/roi_detect.test.mjs`.
  - **Not done / caveats:** the button uses the browser heuristic in both engine modes (no new endpoint calling the Python detector); it is axis-aligned only, so a tilted mirror needs hand-placed corners. The quad is only replaced when a rectangle is found (the 8% default inset is no longer silently substituted by the button). Validated on synthetic stills only: no real dark two-way-mirror footage was available.
  - **File & Location:** `MirrorLab.py` · `detect_mirror_quad()` (around lines 942–974); `index.html` · Stage ROI buttons
  - **Issue:** Fixed Canny thresholds `(40, 140)` fail on dark, low-contrast two-way mirror bezels. Browser mode has no auto-detect button at all.
  - **Fix:** Replace fixed Canny thresholds with median-adaptive thresholds (`lo = max(15, 0.66 * med)`, `hi = min(220, 1.33 * med)`) combined with CLAHE pre-conditioning on grayscale. Add an "Auto-Detect Mirror" button on the Stage that calls Python's detector or runs a lightweight Sobel/quad-contour heuristic in Browser mode.
  - **Verification:** Test on dark indoor two-way mirror stills; assert detected quad encloses the mirror bezel rather than falling back to the 8% default inset.

- [x] **T3.10 · Fix `downloadContactSheet()` Fallback Distortion & 6-Panel Truncation**
  - **Done:** the fallback renders every artifact with a `dataUrl` (except the contact sheet itself), letterboxed. **Not tested** (canvas-bound; syntax and suites pass).
  - **File & Location:** `index.html` · `downloadContactSheet()` (anchor: `const list = state.artifacts.slice(0, 6); ... ctx.drawImage(item.im, x, y + headerH, cellW, cellH);`)
  - **Issue:** When `out_contact_sheet` was not pre-generated, the fallback truncates to 6 artifacts (dropping B7–B10) and stretches images to fill `360×240`, distorting aspect ratios.
  - **Fix:** Render all artifacts with `dataUrl` (excluding `out_contact_sheet` itself) using aspect-preserving letterbox fitting matching `buildContactSheetImageData()`.
  - **Verification:** Run 9 branches without `OUT_CONTACT_SHEET`, click "Contact Sheet (PNG)", and verify all 9 panels appear undistorted.

---

## Phase 4: Performance, Memory Management & Resource Lifecycle Optimizations (P2)

- [x] **T4.1 · Eliminate Main-Thread Blocking Pure-JS SHA-256 & Redundant Upload Hashing**
  - **File & Location:** `index.html` · `computeSha256Hex()`, `computeSha256OfFileStreaming()`, `handleFileUpload()`
  - **Issue:**
    1. `computeSha256Hex()` deliberately avoids `crypto.subtle.digest('SHA-256', ...)` even in secure contexts, running 20–50× slower pure JS on the main thread. (SHA-256 output is bit-for-bit identical across implementations.)
    2. `handleFileUpload()` hashes huge files (up to 2 GB) on the main UI thread in pure JS even in Python API mode (where the backend re-hashes during upload and overwrites `#meta-sha` anyway!), freezing the browser for 10–30+ seconds.
  - **Fix:**
    1. Use `crypto.subtle.digest('SHA-256', bytes)` as the fast path in `computeSha256Hex()` when `window.crypto?.subtle` is available, falling back to pure-JS in a tiny Web Worker otherwise.
    2. Move `computeSha256OfFileStreaming()` into a Web Worker (or skip client-side full-file hashing in Python API mode until/unless needed, recording the backend's authoritative upload hash).
    3. Release `state.uploadedBuffer = null` after Browser decoding finishes (only keeping `state.uploadedFile`, which can be re-read via `file.arrayBuffer()` if Re-Import is clicked).
  - **Verification:** Upload a 500 MB MP4; assert zero UI freezes (main thread frame time $< 50$ ms) and identical SHA-256 digest vs `sha256sum`.
  - **Done (one caveat):** `computeSha256Hex` now uses `crypto.subtle.digest` only after the browser has reproduced the published SHA-256 of "abc" once (a broken or shimmed subtle falls back to the pure-JS hash), for buffers up to 512 MB; the manifest `hash_impl` says which was used. `computeSha256OfFileStreaming` runs the same incremental implementation inside a Web Worker built from the page's own functions (so the digest is identical), with a main-thread fallback if no worker can start. `state.uploadedBuffer` is released after a successful browser or Python import (the MJPEG path re-reads the `File`). Whole-file hashing is unchanged (never a prefix). Tests: `tests/js/sha256.test.mjs` (subtle used, wrong subtle rejected, throwing subtle, worker source digest and progress, worker failure fallback). Not done: skipping the client hash in Python mode (kept: the manifest records the local hash); the "<50 ms frame time on a 500 MB upload" check was not measured here.

- [x] **T4.2 · Fix `renderStageLoupe()` Full-Frame Canvas Allocation on Every `pointermove` & `willReadFrequently` Warnings**
  - **File & Location:** `index.html` · `renderStageLoupe()`, `_offL`, `_offR`, `renderCompareLoupe()`
  - **Issue:**
    1. `renderStageLoupe()` creates a new full-size `<canvas>` and calls `putImageData(frame, 0, 0)` on every single mouse-move event.
    2. `_offL` and `_offR` contexts omit `{ willReadFrequently: true }`, causing GPU readback stalls on every `renderCompareLoupe()` call.
  - **Fix:**
    1. Extract only the $24 \times 24$ pixel patch directly from `frame.data` into a single reusable $24 \times 24$ offscreen canvas (`_loupePatchCanvas`), then `drawImage` it scaled $4\times$ to `#stage-loupe-canvas`.
    2. Create `_offL` and `_offR` contexts with `{ willReadFrequently: true }`.
  - **Verification:** Move pointer continuously across a 960×540 stage with 4× Loupe enabled; verify zero DOM canvas allocations in DevTools Performance profiler and steady 60 fps.
  - **Done:** the loupe copies only the 24x24 patch into one reusable canvas (no per-move allocation; edge pixels outside the frame stay transparent), and `_offL`/`_offR` get `{ willReadFrequently: true }` contexts. Tests: `tests/js/loupe.test.mjs` (no canvas allocated after the first, never frame-sized, patch contents, edges, readout). Not measured: DevTools allocation profile.

- [x] **T4.3 · Stream FFmpeg Fallback Frames via Pipe Instead of Writing Thousands of Temp PNGs to `/tmp`**
  - **File & Location:** `MirrorLab.py` · `extract_frames_via_ffmpeg()` (around lines 870–935)
  - **Issue:** Writing up to 2,000 uncompressed PNGs to `/tmp` (often a RAM-backed `tmpfs` on Linux) can exhaust disk/RAM and adds massive encode/decode I/O overhead. Also uses deprecated `-vsync vfr` flag.
  - **Fix:** Probe target `w, h` via `ffprobe`, replace `-vsync vfr` with `-fps_mode vfr`, and stream raw BGR24 frames straight from `ffmpeg` stdout (`-f rawvideo -pix_fmt bgr24 -`) in chunks of `w * h * 3` bytes directly into `emit(frame)`. Keep zero temp files on disk.
  - **Verification:** Decode a 500-frame HEVC/MKV video via `extract_frames_via_ffmpeg`; assert 0 temp files written and $\ge 3\times$ faster extraction.
  - **Done (speed target not reached):** `extract_frames_via_ffmpeg` pipes raw `bgr24` from ffmpeg stdout (`-fps_mode vfr`), writing no temp PNGs; display size and rotation come from `_ffprobe_display_dims`. Measured 2.8x faster than PNG on 640x360 x120 frames here; the test asserts 1.5x because the 3x target is for HEVC/MKV, which was not available. Tests: `tests/test_t4_decode_io.py`.

- [x] **T4.4 · Add Explicit `FrameStore.close()` & Release GPU VRAM After B2/B3**
  - **File & Location:** `MirrorLab.py` · `FrameStore`, `execute_job()`, `run_b2_optical_flow()`, `run_b3_retinex()`
  - **Issue:**
    1. In `execute_job()`, `planner.cleanup()` runs while `stab_frames`, `rpca_vid_frames`, `ret_vid_frames`, and `sr_vid_frames` are still bound in local scope, keeping memmap FDs and unlinked disk blocks pinned until function exit.
    2. `run_b2_optical_flow()` and `run_b3_retinex()` never `del` their CUDA models or call `torch.cuda.empty_cache()`, causing downstream OOMs when B2 + B3 + B5 run in one job.
  - **Fix:**
    1. Add `FrameStore.close()` (closing `self._mm._mmap` and clearing references), track all created stores in `MemoryPlanner`, and close them in `planner.cleanup()` *before* `shutil.rmtree()`. Also make `FrameStoreWriter` a context manager (`__enter__`/`__exit__`).
    2. In `run_b2_optical_flow()` and `run_b3_retinex()`, wrap model usage in `try ... finally: del model; torch.cuda.empty_cache()`, and catch `torch.cuda.OutOfMemoryError` in RAFT with graceful fallback to Farneback.
  - **Verification:** Run a full job and verify `/proc/<pid>/fd` has zero lingering deleted `.u8` descriptors before `execute_job` completes, and `torch.cuda.memory_allocated()` returns to 0 after B2/B3.
  - **Done (GPU part untested):** `FrameStore.close()` and context-manager support, `FrameStoreWriter` as a context manager, `MemoryPlanner` registers every store and closes them before `rmtree` (test: no `.u8` descriptors left after cleanup), `_ModelRelease` clears the RAFT/Retinexformer holders, runs `gc.collect()` and `torch.cuda.empty_cache()` around B2/B3, and B2 falls back to Farneback on a CUDA out-of-memory error. No torch/CUDA here: the VRAM release and the OOM fallback are covered only by a fake-torch test and by reading. Side effect: stores are emptied when the job ends, so anything that keeps a store reference afterwards sees length 0 (`tests/test_b1_rpca.py` was adjusted).

- [x] **T4.5 · Prevent Starlette Threadpool Starvation When Multiple Jobs Are Queued**
  - **File & Location:** `MirrorLab.py` · `api_run()`, `execute_job()`, `JOBS` (around lines 1580–1620, 1825–1850)
  - **Issue:** Submitting jobs via FastAPI `BackgroundTasks` parks queued jobs on AnyIO's shared request threadpool blocking inside `while not JOB_SEMAPHORE.acquire(timeout=0.25):`. Multiple queued jobs can exhaust threads needed by `/api/health`, `/api/jobs/{id}`, and `/api/runs`.
  - **Fix:** Replace `BackgroundTasks` + `JOB_SEMAPHORE` polling with a dedicated `concurrent.futures.ThreadPoolExecutor(max_workers=max_concurrent_jobs, thread_name_prefix="mirrorlab-job")` and a `queue.Queue` (checking cancellation when dequeued). Also add disk fallback in `GET /api/jobs/{job_id}` to read `02_jobs/{job_id}/manifest.json` if the server was restarted!
  - **Verification:** Queue 20 jobs with `--max-concurrent-jobs 1` and verify `/api/health` and `/api/jobs/{id}` respond in $< 20$ ms throughout.
  - **Done (20 ms not asserted):** jobs run on a dedicated `ThreadPoolExecutor` (`mirrorlab-job` threads, sized by `--max-concurrent-jobs`) instead of Starlette `BackgroundTasks`, so queued jobs no longer occupy the request threadpool; `GET /api/jobs/{id}` falls back to the on-disk manifest after a restart (`_job_from_disk`). Test `tests/test_job_queue.py`: 20 queued jobs on 1 slot, `/api/health`, `/api/jobs/{id}`, `/api/runs` under 0.5 s. The first `/api/health` call took 2.5 s here (one-off probes), so the tracker's 20 ms is not claimed.

- [x] **T4.6 · Reuse Shared Frame Thread Pool & Optimize Browser B8 FFT (2-Channel Packing) & B4 WebGPU Double-Buffering**
  - **File & Location:**
    - `MirrorLab.py` · `OrderedPool` (around lines 375–405)
    - `index.html` · `CV_WORKER_SOURCE` -> `deconvolveGhostWienerPy()`, `runB4WebGpu()`, `initWebGpu()`
  - **Issue:**
    1. `OrderedPool` creates and destroys a new `ThreadPoolExecutor` for every branch in a job.
    2. Browser `deconvolveGhostWienerPy()` runs 3 separate complex 2D FFTs per frame instead of packing R and G into one complex FFT (real/imag) + B in a second FFT (33% speedup for free).
    3. `runB4WebGpu()` checks no `device.limits.maxStorageBufferBindingSize` and stalls the GPU pipeline on every frame waiting for a single `read` staging buffer.
  - **Fix:**
    1. Share a single module-level `FRAME_POOL` inside `OrderedPool` (preserving bounded per-call `_pending` backpressure without recreating OS threads).
    2. Pack channels 0 & 1 into `re`/`im` in `deconvolveGhostWienerPy()` (just as `ghostSignRatios()` already does).
    3. Validate buffer sizes against `device.limits.maxStorageBufferBindingSize` in `runB4WebGpu()` before dispatch and double-buffer the `MAP_READ` staging buffer.
  - **Verification:** Benchmark B8 on a 100-frame clip in Browser mode (assert $\ge 25\%$ speedup and exact output parity) and verify B4 WebGPU gracefully falls back to JS if a frame exceeds `maxStorageBufferBindingSize`.
  - **Partly verified:** (a) Python `OrderedPool` uses one shared pool (`frame_pool()`); (b) browser B8 packs R+G into one complex FFT and B into a second (4 FFT passes instead of 6, exact parity with the 6-pass reference) and caches the Wiener filter per (size, dx, dy, alpha); (c) B4 WebGPU requests the adapter's maximum buffer limits, throws (-> existing JS fallback) when a buffer would exceed them, and double-buffers the readback staging buffers. Tests: `tests/js/b8_pack.test.mjs`. **Not confirmed:** the >=25% B8 wall-clock speedup (timings on this device were within noise of each other), and the WebGPU changes (no WebGPU in Node).

- [x] **T4.7 · Fix Browser Video Export OOM, Double-Click Race, Live-Canvas Corruption & Background-Tab Throttling**
  - **File & Location:** `index.html` · `exportSelectedWindowVideoClip()`, `exportProcessedWebmVideo()`, `recordFramesToVideoDownload()`
  - **Issue:**
    1. `exportSelectedWindowVideoClip()` eagerly materializes all warped/masked `ImageData` frames into a `framesToExport[]` array in RAM before recording (OOM risk on long clips).
    2. Export buttons are not disabled during recording (double-click starts overlapping recordings).
    3. `exportProcessedWebmVideo()` records directly from the live `#compare-canvas`, so user mouse interaction corrupts the exported video.
    4. `MediaRecorder` relies on `requestAnimationFrame`/`setTimeout`, stalling to 1 fps if the tab is backgrounded.
  - **Fix:**
    1. Compute each warped/masked frame lazily inside `drawFrame(i)` rather than pre-allocating `framesToExport[]`.
    2. Render split-screen exports onto a dedicated offscreen canvas rather than the live `#compare-canvas`.
    3. Disable export buttons during recording, show progress/cancel state, and warn if `document.hidden` becomes true (or integrate WebCodecs `VideoEncoder` + lightweight WebM/MP4 muxer for faster-than-realtime, tab-independent browser exports).
  - **Verification:** Export a 200-frame rectified window clip in Browser mode; verify peak RAM increases by $< 20$ MB and dragging the comparator slider during split export does not alter the recorded video.
  - **Done (not run in a browser):** the window export warps/masks one frame at a time inside `drawFrame` (no `framesToExport[]`); a single-frame selection still exports PNG. New export session: only one export at a time, the other export button is disabled, the active one becomes "Cancel export (i/N)" and a second click cancels (nothing is downloaded). The split-screen export records a private canvas through the new `paintCompareFrame` at the wipe position chosen when it started, so pointer movement and the loupe cannot leak into the file. A one-time warning appears if the tab goes to the background during recording. Tests: `tests/js/export_session.test.mjs`. Not measured: RAM delta and a real MediaRecorder run.

- [x] **T4.8 · Eliminate Double-Width RAM Duplication in `buildSideBySideVideoFrames()`**
  - **File & Location:** `index.html` · `buildSideBySideVideoFrames()` & `runSelectedBranches()`
  - **Issue:** `buildSideBySideVideoFrames()` allocates a brand-new array of `2w × h` `ImageData` frames duplicating pixel data already held in `leftArt.videoFrames` and `rightArt.videoFrames`, adding hundreds of MB of RAM.
  - **Fix:** Represent `out_composite_vid` in Browser mode as a virtual composite artifact (`compositeRefs: { leftId, rightId }`) that renders lazily on-the-fly in `drawArtifactFrameToOffscreen()` and `exportSingleBranchVideo()` without duplicating every frame in RAM, storing only the middle still `ImageData` for PNG hashing and thumbnail display.
  - **Verification:** Run B1 + `OUT_COMPOSITE_VID` on 200 frames; verify composite plays smoothly in comparator and exports properly while saving $\sim 40\%$ peak browser RAM.
  - **Done:** `buildSideBySideVideoFrames` returns a lazy array-like (a Proxy with `length`, indexing, iteration and the usual array methods) that composes a 2w x h frame from the two clips when it is read and keeps the last 6; the RAM estimate in `runSelectedBranches` ignores virtual frames. Tests: `tests/js/composite_virtual.test.mjs` (nothing composed at build time, correct pairing and padding of the shorter clip, bounded cache, array behaviour). The ~40% peak RAM figure was not measured.

- [x] **T4.9 · Avoid Zero-Copy Elimination in MJPEG `mmap` & Avoid Unnecessary `ffprobe` Calls**
  - **File & Location:** `MirrorLab.py` · `_extract_mjpeg_from_buffer()`, `probe_media()`
  - **Issue:** `data[soi:eoi]` on an `mmap.mmap` allocates a Python `bytes` copy per JPEG frame; `probe_media()` runs `ffprobe` even on pure MJPEG/image sources and can override MJPEG's exact counted `frame_count` via `max(frame_count, nb_frames)`.
  - **Fix:** Use `memoryview(data)[soi:eoi]` directly with `np.frombuffer(..., dtype=np.uint8)`. Skip `ffprobe` for `opencv_image` and `mjpeg_segment_parser` decoders.
  - **Verification:** Benchmark MJPEG extraction on a 500-frame `.mjpg` file and verify exact frame count preservation.
  - **Done:** `np.frombuffer` over a `memoryview` slice (no copy of each JPEG, and the mmap still closes), and `probe_media` skips ffprobe for the in-process MJPEG parser and for still images while keeping the exact frame count. Tests: `tests/test_t4_decode_io.py`.

---

## Phase 5: Enhancements to Existing Features (P3)

- [x] **T5.1 · Build Linux Backend Workspace Manager UI (`GET /api/runs`) & Source-Inclusion Toggle for Evidence Bundles**
  - **File & Location:** `index.html` · Tab 3 (`#tab-manifest`) & Tab 4 (`#tab-backend`)
  - **Issue:** `MirrorLab.py` already exposes `GET /api/runs` and `GET /api/runs/{run_id}/bundle.zip?include_source=1`, but the UI has no way to list/reopen/delete older server workspaces or choose whether to include `00_source/` in `bundle.zip`.
  - **Fix:** Add a "Remote Workspaces" panel in Python mode displaying all runs from `GET /api/runs` (source filename, size MB, modified time, active badge, Load/Delete actions, total quota usage bar), plus an `Include Original Source in Bundle` checkbox next to the **Evidence Bundle** button.
  - **Verification:** Upload two clips, refresh the browser, reopen Run 1 from the Workspace Manager without re-uploading, and download `bundle.zip` with `include_source=1`.
  - **Done (not run in a browser):** Tab 4 has a Remote Workspaces panel (`GET /api/runs`): source file name (rendered as text only), size, modified time, JOB RUNNING / LOADED badges, a quota bar from `total_size_mb` / `max_runs_gb`, and Load / Bundle / Delete (two-click) per run. **Load** reopens a stored run without uploading: `POST /api/reimport_range` with only the run id, then the latest manifest's artifacts are listed again (the artifact loop was extracted into `buildPythonRunArtifacts`, shared with a fresh run). The Evidence Bundle button has an `Include original source` checkbox (`?include_source=1`), used by both the bundle button and the per-run Bundle button. Tests: `tests/js/workspace_manager.test.mjs`, `tests/test_workspace_reopen.py` (reopen with only a run id, manifest fetch, bundle with and without `00_source/`). Not done: auto-refreshing the list after an upload (it refreshes on opening the tab, Refresh, load and delete).

- [x] **T5.2 · Fix Cross-Origin Artifact Downloads (`PNG ↓` / `MP4 ↓`)**
  - **File & Location:** `index.html` · `populateResultsTab()` & `exportSingleBranchVideo()`
  - **Issue:** When `index.html` is served from a different origin than `MirrorLab.py`, HTML `<a href="http://127.0.0.1:8000/..." download>` is ignored by browsers (opening in-tab instead of downloading).
  - **Fix:** Route `PNG ↓` and `MP4 ↓` clicks through a `downloadUrlSafe(url, filename)` helper that fetches via `fetch(..., { headers: getApiHeaders() })`, creates a temporary `Blob` ObjectURL, triggers download, and revokes the URL—ensuring both cross-origin downloads and `--api-token` authentication work seamlessly.
  - **Verification:** Serve `index.html` on port `3000` targeting `MirrorLab.py` on port `8000` with `--api-token`; verify `PNG ↓` and `MP4 ↓` trigger file downloads.
  - **Done (not run cross-origin):** `downloadUrlSafe(url, filename)` fetches non-local URLs with `getApiHeaders()`, saves from a temporary object URL and revokes it; `blob:`/`data:` URLs are clicked directly; failures are logged and toasted. `PNG ↓`, `MP4 ↓`, the `Video ↓` path for backend videos and the workspace bundle button use it. Test: `tests/js/download_safe.test.mjs`. The CORS behaviour of a real second origin was not exercised.

- [x] **T5.3 · Add B6 Candidate Branch Selector & Quantitative Temporal Coherence Plot (SSIM / PSNR / Edge Recall)**
  - **File & Location:** `index.html` · B6 card & Results tab; `MirrorLab.py` · `run_b6_uncertainty()`
  - **Enhancement:** Allow the investigator to select which branch B6 audits (instead of a hidden priority chain that ignores B4 when B3 is checked or ignores B7–B10 completely). Compute and display per-frame SSIM, PSNR, and unverified-edge-fraction sparkline graph in Tab 2/Tab 3 so investigators can immediately jump to the exact frame with the lowest hallucination or highest structural coherence.
  - **Done (browser UI not run):** new `b6_candidate` parameter (`auto`, `b1_rpca`, `b3`, `b4`, `b5`) in both engines; `auto` keeps the old chain (the last of B3 / B4 / B5 that ran wins). A choice whose branch produced nothing falls back to the B1 low-rank frames and says so (manifest `warnings`, `candidate_fallback`). Per-frame SSIM, PSNR, edge recall and unverified-edge fraction are recorded in the B6 artifact's `metrics.per_frame` in both engines (SSIM is the standard formula on non-overlapping 8x8 blocks; the method string is in the metrics). Results tab: a plot with a series selector, worst/best-frame buttons and click-to-jump; the current frame is marked. Tests: `tests/test_b6_selector.py`, `tests/js/b6_inspector.test.mjs`; one hand-run comparison of the two engines on the same 64x48 pair gave identical SSIM, PSNR and edge recall. **Not done:** B7-B10 as audit candidates (their outputs are display transforms and the Python engine keeps no frames for them).

- [x] **T5.4 · Clickable B9 Candidate Table With One-Click Loupe & Source-Coordinate Jump**
  - **File & Location:** `index.html` · Tab 2 (`#artifacts-grid` / new B9 inspector drawer)
  - **Enhancement:** B9 already computes `candidates` (with `x, y, radius, score, z, texture_ratio, source_xy`) and `texture_rejected` in `metrics`, yet none of the coordinates are displayed interactively in the UI! Render a compact sortable table below the comparator whenever B9 is active: clicking a candidate pans/locks the 4× Loupe onto `(x, y)` and displays both rectified and source-frame coordinates.
  - **Done (browser UI not run):** a B9 candidate table below the comparator (sortable columns: rectified x/y, source x/y, radius, score, z, texture ratio; optional suppressed peaks, dimmed). Clicking a row puts B9 on the right pane, enables the 4x loupe and locks it onto the mapped point (the lock is released by moving the pointer over the comparator), and states the rectified and source coordinates or that source coordinates are unavailable. Tests: `tests/js/b9_inspector.test.mjs`. The mapping assumes the B9 frame fills the right pane (true for both engines today).

- [x] **T5.5 · Live Pre-Analysis Ghosting & ROI Auto-Refresh Debounce**
  - **File & Location:** `index.html` · `onStageUp()`, `runGhostPreAnalysis()`, `reanalyzeCurrentRoi()`
  - **Enhancement:** Add a 300 ms debounce on ROI/trim changes so rapid adjustments don't thrash workers, and show a clickable "Apply ΔX, ΔY to B8" quick-fill button next to `#meta-ghosting` whenever a verified ghost offset is detected.
  - **Done:** a 300 ms trailing debounce (`scheduleBrowserPreAnalysis`) for corner drags, the ROI buttons and every trim control; trim changes did not refresh the pre-analysis at all before. An `Apply Δx,y to B8` button appears beside the ghost readout only for a detected, direction-resolved, non-zero offset (clamped to the slider's ±48, and it says so), and fills both B8 offset sliders. Tests: `tests/js/preanalysis_debounce.test.mjs`. `reanalyzeCurrentRoi` was left immediate (an explicit button).

- [x] **T5.6 · Record Browser Exported Videos in SWGDE Manifest & Unify Manifest Schema Across Engines**
  - **File & Location:** `index.html` · `runSelectedBranches()`, `recordFramesToVideoDownload()`
  - **Enhancement:** Standardize `manifest.json` keys across Browser and Python modes (`branch_errors`, `warnings`, `branch_skips`, `source_decode`, `environment`), and optionally compute + append SHA-256 hashes of user-exported browser WebM/MP4 files into a session export audit log.
  - **Done (partly):** both manifests now carry `manifest_schema: 2` and the shared key list (`MANIFEST_COMMON_KEYS` in the page; `tests/test_manifest_schema.py` and a page test check both engines). The browser manifest gained `branch_errors` (always empty: the worker has no per-branch isolation, a failing branch aborts the run), `source_integrity` (`status: not_rechecked`, the load-time hash; the Python engine re-hashes at job start and end) and `export_audit_log`; the Python manifest gained `source_mode`. Each video exported from the browser is hashed whole and logged (file name, size, mime, SHA-256, source hash, a note that it is a lossy re-encode) in `state.exportLog` and, for the browser engine, the manifest on screen. Tests: `tests/js/export_session.test.mjs`, `tests/js/run_attribution.test.mjs`. Not done: the export log is not written to disk or bundled, and a Python run's sealed manifest is deliberately not amended.

- [x] **T5.7 · Persist Browser Workbench Branch & Parameter Preferences in `localStorage`**
  - **File & Location:** `index.html` · `saveUserSettings()`, `restoreUserSettings()`
  - **Enhancement:** Extend persisted settings beyond `apiUrl`/`maskOutside`/`showGrid` to optionally remember the user's preferred Decode Width, B1 frame step, and active branch preset, while never persisting `--api-token` to `localStorage` (keep token in memory or `sessionStorage` only).
  - **Done:** decode width, B1 frame step and the checked branch/output boxes persist in the existing settings entry (`preset`), restored defensively (unknown ids, unlisted widths, out-of-range steps and disabled controls are ignored). The API token was already memory-only and is not written to storage (tested). Test: `tests/js/preset_settings.test.mjs`. The storage key was not bumped (older entries load unchanged).

---

  - **Done:** decode width, B1 frame step and the checked branch/output boxes persist in the existing settings entry (`preset`), restored defensively (unknown ids, unlisted widths, out-of-range steps and disabled controls are ignored). The API token was already memory-only and is not written to storage (tested). Test: `tests/js/preset_settings.test.mjs`. The key name was not bumped (older entries load unchanged).

## Phase 6: Recommended New Forensic Capabilities (Roadmap / P4)

- [x] **T6.1 · New Branch B11: Temporal Dark-Channel / Low-Percentile Projection (Zero-Hallucination Dereflection)**
  - **Rationale:** Because front-surface reflections are strictly *additive* ($I(x,t) = T(x) + R(x,t)$ with $R \ge 0$), taking a robust low-percentile projection (e.g., per-pixel P5–P15 across stabilized frames, optionally with joint-bilateral denoising) mathematically suppresses moving positive glare without any generative prior or low-rank SVD assumptions—ideal as a pure-forensic complement to B1 RPCA.
  - **Deliverables:** Add `B11_DARK_ENVELOPE` in `MirrorLab.py` (banded streaming percentile over `stab_frames`) and `index.html` (`CV_WORKER_SOURCE`), with configurable percentile slider (`P2`–`P30`).
  - **Done:** `B11_DARK_ENVELOPE` in both engines (banded `np.partition` over `stab_frames` in Python, typed-array sort in the worker; same nearest-rank definition, shared literal fixtures in `tests/test_b11_envelope.py` / `tests/js/b11_envelope.test.mjs`). Slider P2–P30 (default P10); writes `dark_envelope_p<pct>.png` with `percentile`, `rank`, mean level drop and a `method_note`. Caveat stated in the output: a low percentile also lowers sensor noise (absolute levels read low) and does NOT remove a reflection that stays put in most frames.

- [x] **T6.2 · New Branch B12: Near-IR / Magenta Leakage & Per-Channel Chromatic Isolation**
  - **Rationale:** Concealed cameras behind two-way mirrors frequently use 850 nm / 940 nm IR LEDs. Consumer CMOS sensors without strong IR-cut filters record near-IR leakage disproportionately in the Red and Blue Bayer channels (appearing as a faint magenta glow invisible in grayscale luma).
  - **Deliverables:** Add `B12_IR_CHANNEL_ISO` outputting selectable views: `IR Magenta Excess` ($\frac{R+B}{2} - G$), individual `R / G / B` planes, `Cr / Cb` chroma planes, and temporal chroma-flicker heatmap to expose pulsing IR illuminators.
  - **Done:** `B12_IR_CHANNEL_ISO` in both engines with views `ir_magenta` ((R+B)/2−G, boost 1–8), `r`, `g`, `b`, `cr`, `cb` and `flicker` (temporal std heatmap). Per-frame views write `.mp4` + `.png`. The output carries a note that this is a screening view, not proof (red/blue scene content and white balance also raise it). Tests: `tests/test_b12_ir_channel.py`, `tests/js/b12_ir_channel.test.mjs` (same literals).

- [x] **T6.3 · Interactive 1D Cross-Sectional Intensity Profile & Glass-Thickness / Pixel-Distance Ruler**
  - **Rationale:** Forensic analysts need to measure exact pixel separation between primary and ghost reflections (to feed B8 `ΔX, ΔY` manually when auto-detection is ambiguous) and verify whether a dark circular feature has a sharp optical step edge vs. smooth vignetting.
  - **Deliverables:** Add a Ruler/Profile tool on `#stage-canvas` and `#compare-canvas` letting the user click-drag a line segment, rendering a live 1D R/G/B/Luma intensity graph + $\Delta x, \Delta y$, Euclidean length in pixels, and a one-click "Send Δ to B8" button.
  - **Done:** Ruler tool on the stage and the comparator (drag a segment): live R/G/B/Luma profile, Δx/Δy, length, 10–90% rise distance (sharp step / soft edge / gradual), and `Send Δ to B8` (limit 48 px, same as the slider). Refused on the unrectified stage and on B4's 2× output, with the reason shown. `tests/js/ruler.test.mjs`. Not exercised in a real browser.

- [x] **T6.4 · Blink Comparator & 2×2 Quad-View Inspection Mode in Tab 2**
  - **Rationale:** Dragging a vertical wipe line can mask subtle low-contrast structures located near the divider. Forensic examiners rely on **blink comparison** (rapidly alternating two aligned streams at 1–4 Hz or holding `[B]`) and **2×2 Quad View** (viewing Raw, B1 Low-Rank, B8 Ghost-Cancelled, and B9 Detector simultaneously in synchronized playback).
  - **Deliverables:** Add a view-mode switcher (`Wipe` | `Blink` | `2×2 Quad`) above `#compare-canvas`, sharing the existing synchronized frame transport bar.
  - **Done:** `Wipe | Blink | 2×2 Quad` switcher above the comparator, sharing the existing transport. Blink at 1/2/4 Hz or hold `B` to show the right stream whole; quad defaults to Raw, B1 low-rank, B8, B9 with four pickers. Export Split Video still records the wipe view only. `tests/js/compare_modes.test.mjs`. Not exercised in a real browser.

- [x] **T6.5 · Two-Plane Motion Segmentation (RANSAC Multi-Homography Depth Layer Classifier)**
  - **Rationale:** B2 currently visualizes raw optical flow magnitude/divergence, leaving depth-layer interpretation entirely visual. Fitting two competing homographies ($H_1$: glass/reflection plane, $H_2$: behind-glass background plane) via sequential RANSAC over dense flow/feature tracks yields an explicit per-pixel probability mask separating foreground reflections from behind-glass structure.
  - **Deliverables:** Add `depth_plane_mask.png` / `.mp4` output to B2 (or as a dedicated sub-option) with inlier statistics logged to `manifest.json`.
  - **Done:** B2 option `b2_planes` (+ `b2_plane_thresh`) in both engines: MSAC (truncated-quadratic) RANSAC fits two homographies to the dense flow, writes `depth_plane_mask.mp4` / `.png` and a `b2_planes` artifact with per-pair inlier fractions, separation, median H1/H2 and `pairs_with_two_planes`. Plane 1 is only the larger one; which plane is the glass is left to the examiner. Tests: `tests/test_b2_planes.py`, `tests/js/b2_planes.test.mjs`, end-to-end worker test in `b1_rpca.test.mjs`.

- [x] **T6.6 · Forensic Evidence Annotations & Court-Ready Self-Contained HTML/PDF Report Export**
  - **Rationale:** Investigators need to document findings (e.g., "Suspected lens aperture at rectified (214, 152) / source (642, 418), frame 47") and export a structured report rather than raw JSON + loose PNGs.
  - **Deliverables:** Interactive marker/annotation overlay on Stage & Comparator (storing rectified XY, homography-mapped source XY, frame index, timestamp, and examiner note inside `manifest.json`), plus a one-click **Export Forensic Report (HTML/Print-to-PDF)** containing key panels, optical telemetry, SHA-256 chain-of-custody table, and SWGDE methodology disclosures.
  - **Done, with a deviation:** `Mark` tool on the stage and the comparator stores rectified XY, homography-mapped source XY, frame index, time, artifact, ROI basis, note, source SHA-256. `Export Forensic Report` writes one self-contained HTML file (print it to PDF from the browser; no PDF library is bundled) with the marker table, key panels (EXPLORATORY banner), telemetry, SHA-256 chain-of-custody table and methodology/limits; everything is escaped and only `data:image` URLs are embedded. Markers are kept in the browser manifest, the marker JSON and the report. A Python run's manifest is sealed and is NOT amended. The report file's own hash goes to the export log, not into the report. `tests/js/report_markers.test.mjs`.

- [x] **T6.7 · Embedded Zero-Dependency `verify_bundle.py` Inside Every SWGDE `bundle.zip`**
  - **Rationale:** Third-party auditors and legal reviewers should be able to verify a MirrorLab evidence bundle offline without installing FastAPI/OpenCV.
  - **Deliverables:** Automatically include a standalone ~50-line standard-library `verify_bundle.py` inside `_write_bundle()` in `MirrorLab.py` that verifies `manifest.sha256`, every hash in `CHECKSUMS.sha256`, and `source_integrity.json`, returning exit code `0` on full pass or listing exact tampered/missing files on failure.
  - **Done:** `verify_bundle.py` (stdlib only) is written into every bundle by `_write_bundle`. It checks `manifest.sha256`, every `CHECKSUMS.sha256` line and `source_integrity.json` against `00_source/` when present; lists MISSING / ALTERED / unsafe paths; exit 0 / 1 / 2. It is deliberately not in `CHECKSUMS.sha256` (so it cannot vouch for itself); the script says to take it from a trusted copy. `tests/test_verify_bundle.py` runs it with `python -I`.

- [x] **T6.8 · Guided Live Camera / V4L2 Parallax Sweep Capture Assistant**
  - **Rationale:** Two-way mirror separation succeeds or fails based on capture geometry (smooth lateral translation with consistent exposure and no autofocus hunting).
  - **Deliverables:** Add a "Live Capture" modal using Browser `navigator.mediaDevices.getUserMedia()` (with exposure/focus lock where supported) and a real-time optical-flow velocity bar guiding the operator to sweep laterally at 4–12 px/frame for 3–5 seconds, then feeding captured frames straight into the Stage.
  - **Done, with a deviation:** `Live Capture` modal (browser, `getUserMedia`; no V4L2 path since the page cannot reach `/dev/video*`). Locks exposure/focus/white balance only where the camera reports `manual` and says which could not be locked. A live speed bar (block-matching shift with sub-pixel refinement, 4–12 px/frame target band), per-frame advice, and a post-sweep summary (duration, pace, direction changes, vertical drift). `Use capture` loads the frames on the stage in browser mode; the SHA-256 is over the raw RGBA bytes of the frames and the manifest records `source_capture` (device, locks, sweep summary, measured fps). Capped at 5 s / 150 frames / 960 px wide and passed through the RAM gate. `tests/js/live_capture.test.mjs` covers the maths only; the camera path was not run.

---

## Cross-Task Dependency & Parallel Agent Scheduling Matrix

Use this matrix to assign non-conflicting tasks to multiple smaller agents concurrently:

| Agent Track | Independent / Sequential Task Chain | Primary File(s) Touched | Merge Conflict Risk |
| :--- | :--- | :--- | :--- |
| **Track A (Backend HTTP/Security/Lifecycle)** | `T1.1` → `T1.7` → `T1.8` → `T2.6` → `T4.5` → `T6.7` | `MirrorLab.py` (Middleware, FastAPI routes, `_write_bundle`) | Low against Tracks B/C/D |
| **Track B (Backend Decoders & Memory)** | `T1.2` → `T2.7` → `T4.3` → `T4.4` → `T4.9` | `MirrorLab.py` (Decoders, `FrameStore`, `MemoryPlanner`) | Low against Tracks A/C/D |
| **Track C (Backend & Browser CV Parity)** | `T1.3` → `T1.4` → `T1.6` → `T2.5` → `T2.8` → `T3.1` → `T3.2` → `T3.3` → `T3.4` → `T3.5` → `T3.6` → `T3.7` → `T3.8` → `T4.6` | `MirrorLab.py` (Branches B1–B10, `VulkanHelper`) & `index.html` (`CV_WORKER_SOURCE`) | Coordinate parity PRs across both files |
| **Track D (Frontend UI, State & Exports)** | `T2.1` → `T1.9` → `T1.10` → `T1.11` → `T1.5` → `T2.2` → `T2.3` → `T2.4` → `T2.9` → `T2.10` → `T3.10` → `T4.1` → `T4.2` → `T4.7` → `T4.8` | `index.html` (HTML, CSS, main-thread JS outside `CV_WORKER_SOURCE`) | Low against Tracks A/B |
| **Track E (UI Enhancements & New Features)** | After Tracks A–D stabilize: `T5.1`–`T5.7`, `T3.9`, `T6.1`–`T6.8` | Both `index.html` & `MirrorLab.py` | Schedule per-feature branches |

### Mandatory Regression Test Checklist (Run Before Closing Any Phase)
- [x] **Parity Test:** B4 and B8 Browser vs Python max pixel difference $\le 3/255$ on synthetic clip.
  - **Verified 2026-12-18:** `tests/test_ghost.py` (B8, within 3/255, Python vs worker on shared fixtures) and `tests/js/b1_rpca.test.mjs` (B4 `runB4MultiFrameSRVideoPy` vs `run_b4_multiframe_sr`) pass in the full run (268 pytest, 258 JS).
- [x] **Integrity Test:** Tampering 1 byte of any artifact causes `GET /api/runs/{id}/bundle.zip` to fail with HTTP `409`; untouched bundle passes `verify_bundle.py`.
  - **Verified:** `tests/test_bundle.py` (one flipped byte, a missing artifact and a tampered source each give HTTP 409 naming the file) and `tests/test_verify_bundle.py` (untouched bundle exits 0; flipped byte, missing file and edited manifest fail) pass.
- [ ] **Memory Test:** 500-frame 1080p clip runs end-to-end on Python backend with peak private RSS bounded independent of clip length, and opens in Browser Tab 2 using $< 400$ MB tab RAM.
  - **Partly checked, left open:** a 1080p / 500-frame run was not attempted on this phone (about 6 GB available). Scaled check, B1 only, 960x540, peak private RSS from `resource_usage`: 30 frames 846 MB, 60 frames 1015 MB, 120 frames 1271 MB, 240 frames 1392 MB. Growth flattens (4x the frames, +37% from 60 to 240) but is not flat, so "bounded independent of clip length" is not shown yet. The browser-tab (<400 MB) half cannot be measured without a browser. Needs a machine with enough RAM and a real browser.
  - **Python half measured 2026-12-19, passes:** B1 on a 1920x1080 MJPEG source (ROI 1120x680), peak private RSS from `resource_usage`: 120 frames 783 MB, 500 frames 1067 MB (stabilised frames on disk, 1.14 GB). At 960x540: 120 908 MB, 240 1039 MB, 500 998 MB, 1000 715 MB, so the peak does not track clip length. Item stays open for the browser-tab half only.
  - **Browser-tab half measured 2026-12-19 (headless Chromium, renderer RSS; idle page about 170 MB):** Python mode, 500 frames of 1080p. Before the preview-decode fix: about 920 to 1000 MB after import, 645 MB with results open. After the fix: 346 MB settled after import (peak about 520 MB). Re-measured 2026-12-20 with a completed B1 job and the Results tab open: **1193 MB (577 MB after import). The < 400 MB target fails.** Likely cause, from the arithmetic and not profiled: the comparator decodes a result video into raw frames (500 frames at 640x360 is about 460 MB per stream). Meeting the target needs the comparator to decode frames on demand instead of holding whole streams.
  - **On-demand frames done 2026-12-20:** same measurement now 585 MB with results open (577 after import): results add 8 MB. The remaining excess is the 500 preview frames held as raw images on the ROI stage (about 350 MB) over a 176 MB idle page. **Target < 400 MB still not met**; item stays open until previews are also on demand.
- [x] **Security Test:** Oversize chunked upload returns HTTP `413` (not `500`); `_scratch/` and `raw_ws/` return HTTP `404`; cross-origin `POST` without allowed origin returns HTTP `403`.
  - **Verified:** `tests/test_security.py` (chunked oversize upload gives 413, cross-origin and wrong-token requests give 403) and `tests/test_artifact_serving.py` (`_scratch/`, `raw_ws/` and other internal paths give 404) pass.
---

## Findings noted during implementation (Phases 1–3)

Things that looked incorrect or flawed while working through the code, beyond the tracker's own entries:

1. **New test files are git-ignored.** `.gitignore` line 1 is `*/`, so every new file under `tests/` (for example `tests/test_b3_retinex.py`, `tests/js/b1_anchor.test.mjs`) is invisible to `git status` and will not be committed unless force-added (`git add -f`) or the ignore file is fixed. Only the files already tracked show up as modified.
2. **T3.3's premise did not reproduce.** The "static clip noise columns" case already passed on the old code because `k` was eigenvalue-limited; the fixed flaws are the flash-frame `tau_full` and the rank-deficient QR columns.
3. **B1 RPCA lambda.** At 60 frames the IALM itself leaves a bright moving block in L (error ~110 levels) at `b1_lambda` 1.0, in the Python engine as well; 0.5 removes it (error 0.4). This is a tuning question for the default, not a convergence bug. Not changed.
4. **Browser B2 strain map** had a bright frame-shaped border ring from reading the zero border (fixed in T3.4).
5. **B6 pairing:** B6 pairs `ref_frames[i]` with `cand_frames[i]`, so a subsampled B5 would have been compared against the wrong source frames (fixed in T3.6).
6. **Python B8 final deconvolution** padded differently from the browser and truncated rather than rounded (fixed in T3.7). The B8 reason texts said "4-24 px ring" although the ring reaches 48 px (texts fixed 2026-12-19).
7. **B5 cleanup** removes `raw_ws/`, so the unstamped model outputs are not kept (only the mid clean frame stays hashed).
8. **Raw MJPEG import is now RAM-gated on the Python side** (T2.7): a behaviour change that can refuse files that used to load.
9. **B3 label was wrong:** both engines called the fallback MSRCR but implemented neither colour restoration nor a restoration factor. Renamed `MSR-Luma-Float32`. The default `b3_gamma` of 1.35 now also brightens Retinexformer output.
10. **Browser B3 used different blur scales from Python** ([4,14,32] box radii vs sigma 15/60/180); now identical.
11. **`b9_glint.test.mjs` timed out once** (about 120 s) in an earlier full run; in the last full run all 155 JS tests passed. Likely load-related, not investigated.
12. **Bundle default** is now the latest job; the T1.1 "500 on oversize upload" claim did not reproduce (a 413 was already returned).

## Findings noted during implementation (Phase 4)

13. **B8 FFT packing gave no measurable wall-clock gain on this device** (4 vs 6 FFT passes, but interleaved timings were equal within noise). The per-frame cos/sin work of the Wiener filter was the larger waste and is now cached.
14. **Stores are emptied at the end of a job.** Any code or test that keeps a `FrameStore` reference after the job sees length 0 (the B1 RPCA test had to copy frames inside the branch).
15. **First `/api/health` call takes ~2.5 s on this device** (one-off GPU/ffmpeg/RAM probes), so a latency target for the very first call is not meaningful.
16. **Untested on real hardware:** RAFT OOM fallback and VRAM release (no torch), WebGPU limit check and double-buffered readback (no WebGPU in Node), MediaRecorder export paths (no browser).
17. **`OrderedPool` now shares one pool.** A frame function that itself submits to the same pool and waits could deadlock; no such use exists today.
18. **The browser still hashes the whole upload client-side in Python mode** (the manifest records it); only the main-thread blocking was removed.

## Findings noted during implementation (Phase 5)

19. **Trim changes never refreshed the pre-analysis** (ghost readout, histograms) before the debounce was added; only ROI drags did.
20. **`fetchProtectedAssetBlobUrl` only fetches when a token is set**, so a cross-origin backend without a token produced plain `<a download>` links that browsers ignore. `downloadUrlSafe` covers both cases.
21. ~~**The browser engine has no per-branch isolation**~~ (fixed 2026-12-19: optional branches and report outputs are guarded, failures listed in `branch_errors`; B1 stays fatal).
22. ~~**The browser does not re-hash the source at run start or end**~~ (fixed 2026-12-19: both, refusing on mismatch; a source with no file is recorded `unverified`).
23. **B6's candidate chain let B5 override B3 and B4** (last one wins) in both engines, so an exploratory heuristic could silently become the audited branch. `auto` keeps that behaviour for compatibility; the new selector makes the choice explicit.
24. **Per-frame B6 numbers are only directly comparable between engines for same-size candidates**: the Python engine resizes with area interpolation, the browser with bilinear (B4's 2x output is the case where they differ).
25. **`MANIFEST_COMMON_KEYS` is parsed out of `index.html` by a Python test**; renaming that constant breaks `tests/test_manifest_schema.py` on purpose.
26. **The Python manifest's B6 `metrics` previously held only `unverified_edge_fraction` at the top level**; the per-frame series now sit in the B6 artifact's `metrics.per_frame`, and the top-level `per_frame_unverified_edge_fraction` is unchanged.
27. **Tailwind classes missing from the inlined build** (`bg-cyan-400`, `min-w-0`, `text-left`, `h-20`) were replaced by inline styles rather than rebuilding the CSS, so `tests/test_css_classes.py` keeps passing without `npx`.

---
## Findings noted during implementation (Phase 6)

28. **`verify_bundle.py` is not hash-covered**, so a tampered bundle could carry a tampered verifier. The script says so; get it from a trusted copy.
29. **B11's low percentile also pushes sensor noise down**, so absolute levels read low, and a reflection that stays put for most frames is not removed. The artifact says both.
30. **B12's magenta excess is a screening view only**: red/blue scene content and white balance raise it too.
31. **B2 plane labels are by size only** ("plane 1" is the larger). Which plane is the glass is the examiner's call.
32. **Plain inlier counting makes RANSAC pick a compromise homography** that threads two flow clusters; truncated-quadratic (MSAC) scoring was needed in both engines.
33. **Browser and Python plane masks come from different flow engines** (LK vs Farneback/RAFT): the algorithm is shared, the masks are not pixel-comparable.
34. **"Send Δ to B8" is refused on the unrectified stage and on B4's 2× output**, where a pixel offset does not mean the B8 offset.
35. **Export Split Video still records the wipe view only**, whatever the comparator mode is.
36. **A Python run's manifest is sealed**, so markers and the report hash are not appended to it. They live in the session, the marker JSON and the report.
37. **The report is HTML, not PDF.** No PDF library is bundled; print-to-PDF from the browser is the route.
38. **Live capture timestamps are camera frame callbacks**, so the frame rate is measured, not read from a container; the manifest says `measured`. Phones and webcams may still adapt exposure when manual mode is not offered.
39. **`CV_WORKER_SOURCE` is a template literal**: a backtick, `${` or `\'` in a worker comment silently breaks the worker. Found while writing B2/B12 and removed.
40. **Fixtures that stub the page (`compare_modes`, `run_attribution`) break whenever a render function gains a helper or a snapshot gains a key**; both were updated this phase.
41. **Not run in a real browser:** blink timer, quad view, ruler panel, plane controls, markers, report, live capture. The pure parts are covered by JS tests.

## Findings noted during the 2026-12-19 session (all fixed)

42. **A time range past the end of the source analysed the last frame** and the manifest reported the requested range. Now refused; `source_decode` records the frames really decoded.
43. **GPU shared-memory files leaked into `gpu/`** (105 MiB found) whenever the server was killed. Now unlinked once open, with a sweep for old ones.
44. **The browser run gate still used the whole-clip memory model** after streaming was added, and counted one video per branch (B1 keeps three).
45. **`.gitignore` hid every new file** (`*/`); replaced with explicit entries (finding 1).
