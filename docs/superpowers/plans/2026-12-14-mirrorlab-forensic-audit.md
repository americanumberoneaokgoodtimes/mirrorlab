# MirrorLab 0.9.3 Forensic Audit and Remediation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make MirrorLab a complete, correct, field-ready, high-performance video forensic tool by fixing the defects found in the 2026-12-14 audit of `index.html` and `MirrorLab.py`.

**Architecture:** Both engines and both single-file layouts stay. Each fix lands in the backend, the frontend, or both, with a test in a new `tests/` harness (pytest for Python; `node --test` for page and worker functions).

**Tech Stack:** Python 3.12, FastAPI, NumPy, OpenCV, ffmpeg; vanilla JS and a Blob Web Worker; pytest; Node.

**Spec:** The audit request (2026-12-14): "find any incomplete implementations and incorrect integrations. Find all logic errors and possible problems with the algorithms. Look for any performance matrix incorrectness. Optimize the functions for completeness. Full forensic audit of the main html file and the server python file. ... Goal: Complete and correct, field-ready high-performance video forensic."

## Global Constraints

- `runs/` holds real evidence. No test or task reads, writes or deletes it; tests use temporary directories.
- Keep `safe_run_dir` / `RUN_ID_RE`, run-root path confinement, `hmac.compare_digest` token checks and `MAX_UPLOAD_BYTES`.
- B4 and B8 change in both engines together and stay within 3/255.
- Never hash a prefix: `source_sha256` covers the whole file.
- Framerate provenance is reported, never silently assumed.
- Keep the streaming pipeline: no whole clips in lists or float stacks (`FrameStore`, `StreamedOutput`, `parallel_frames`).
- Run numpy with `OPENBLAS_CORETYPE=ARMV8` on ARM.
- After Tailwind class changes run `sh tailwind/rebuild.sh`.
- Record changes in `CHANGELOG.md`; bump `APP_VERSION` in backend, frontend, `<title>` and badge together, and rename the settings key.
- Commit only with the owner's authorization. `MirrorLab.py` is currently untracked and `index.html` modified: baseline them first (Task 0).

## Review Focus

1. Variable-frame-rate phone or DVR footage: timestamps must be the file's, not `index / fps` (Task 12).
2. A truncated or damaged clip: the shortfall must be reported, never a silent shorter result (Task 11).
3. Featureless or noisy footage: detectors must report nothing (Tasks 17, 18).
4. High-speed (above 120 fps) footage: output timing must stay true (Task 13).
5. A second file loaded in the same session: no byte, hash, probe or ROI from the first may carry over (Task 1).

---

## How to read this tracker

**Severity:** P0 = wrong or altered evidence, false finding, data loss or security hole. P1 = forensic validity or provenance. P2 = functional bug or robustness. P3 = performance and polish.

**Evidence level:** **[R]** reproduced by running the code. **[C]** confirmed by reading the code. **[S]** suspected from reasoning; reproduce before fixing.

Line numbers refer to the working tree on 2026-12-14. Symbol names are authoritative if lines drift.

### What was checked, and what was not

- Read: `index.html` (app code; the generated Tailwind CSS block was only sampled) and all of `MirrorLab.py`.
- `MirrorLab.py` compiles and the page script passes `node --check`.
- Found sound: streaming SHA-256 (`createSha256Stream`, 9 sizes match Node); run-path confinement; constant-time token compare; ECC warp composition; B4 median selection networks; raw `.mjpg` decode (300/300 frames); B8 offset estimator parity between engines on 3 identical images.
- **Not executed:** a real browser (import, MediaRecorder, canvas UI), WebGPU, the Vulkan helper, RAFT, Retinexformer, WindowSeat weights. `gpu/` sources were not audited. Findings there are [C] or [S].

### Probe results (run 2026-12-14)

| Probe | Result |
|---|---|
| B9 on pure sensor noise | Python: 3 "hits". Browser: 3 hits, top score 1.0, absolute peak 0.34 |
| Ghost "detected" on blurred scene with no ghost | `True`, ratio 0.299 at 4 px (the inner edge of the search ring) |
| Ghost "detected" on real 0.35-strength ghosts | `False` in all 3 cases |
| Ghost offset, true (-12, 6) | (12, -6): wrong direction |
| Ghost offset, textured image, true (12,6) / (-12,6) | (3,3) / (4,0) in both engines; no-ghost returns a 4 px offset that would be applied |
| Decode, selected span 2700 frames | 30 random seeks (span 2400: 0) |
| `H264Writer(fps=240)` | file written at 15 fps |
| MP4 cut to 55% | 43 frames decoded, meta says 120, no flag |
| Job without B6 | manifest says `unverified_edge_fraction: 0.0` |
| Manifest of a frame-range job | no `fps_source`, frame range, frame indices or decoder |
| Artifact overwritten, then `bundle.zip` | 200 OK, CHECKSUMS all pass, manifest hash no longer matches |
| `Origin: null` | list runs and DELETE preflight allowed; foreign `Host` accepted |
| B5 child writing ~300 KB to stderr | parent hangs until cancelled |
| Browser stabiliser, true shift 16 px | returns (11, -1) with no warning |

### Tracker

| # | Sev | Ev | Task | Done |
|---|---|---|---|---|
| 0 | — | — | Test harness and baseline | [ ] |
| 1 | P0 | C | Stale upload buffer mixes files | [ ] |
| 2 | P0 | C | Results attributed to a file loaded mid-run | [ ] |
| 3 | P0 | C | FNV-1a written as `sha256` | [ ] |
| 4 | P0 | R | Any web page can read and delete evidence | [ ] |
| 5 | P0 | C | Disk quota silently deletes old runs | [ ] |
| 6 | P0 | R | Bundle re-blesses tampered artifacts | [ ] |
| 7 | P1 | R | Server manifest lacks provenance; false 0.0 metric | [ ] |
| 8 | P1 | C | Browser manifest lacks provenance and video hashes | [ ] |
| 9 | P1 | C | Exports leave no record | [ ] |
| 10 | P0 | R | Long clips decoded by random seek | [ ] |
| 11 | P0 | R | Silent frame loss on damaged media | [ ] |
| 12 | P1 | C | Timestamps assume constant frame rate | [ ] |
| 13 | P0 | R | High-fps output written at 15 fps | [ ] |
| 14 | P0 | C | Browser import drops frames silently | [ ] |
| 15 | P1 | C | Assumed fps labelled "measured"; range ignored | [ ] |
| 16 | P1 | C | WebM export changes playback timing | [ ] |
| 17 | P0 | R | B9 always flags lenses | [ ] |
| 18 | P0 | R | Ghost detection and auto-deconvolution are wrong | [ ] |
| 19 | P1 | C | Pre-analysis metrics fabricated or meaningless | [ ] |
| 20 | P1 | C | "Hallucination" metric overclaims | [ ] |
| 21 | P0 | C | Enhanced pixels labelled low-rank and fed downstream | [ ] |
| 22 | P1 | R | Browser stabiliser fails silently past 10 px | [ ] |
| 23 | P1 | C | Server registration failures blend in | [ ] |
| 24 | P1 | C | Browser analyses at ≤440×340, undisclosed | [ ] |
| 25 | P1 | C | B2 "divergence" is not divergence | [ ] |
| 26 | P1 | C | B10 bands ignore frame rate | [ ] |
| 27 | P1 | C | B4 injects content from other times | [ ] |
| 28 | P1 | C | Per-frame normalisation causes flicker | [ ] |
| 29 | P1 | C | Method labels and engine notes mislead | [ ] |
| 30 | P0 | C | Engine switch discards ROI or swaps evidence | [ ] |
| 31 | P1 | C | Comparator desync and wrong loupe coordinates | [ ] |
| 32 | P2 | R | B5 hangs; truncates to 24 frames | [ ] |
| 33 | P2 | S | Queued jobs can starve the server | [ ] |
| 34 | P2 | C | Hangs that cannot be cancelled | [ ] |
| 35 | P2 | C | WebGPU errors give blank output; no GPU switch | [ ] |
| 36 | P2 | C | Stale or unvalidated UI state | [ ] |
| 37 | P2 | C | Report sheet not field-ready | [ ] |
| 38 | P2 | C | RAM gate blind for MJPEG | [ ] |
| 39 | P3 | C | Performance | [ ] |

### Metric and matrix correctness register

| Metric / computation | Verdict | Task |
|---|---|---|
| `unverified_edge_fraction` | 0.0 when not computed; heuristic named as hallucination measure | 7, 8, 20 |
| `ghosting.detected` / `peak_ratio` | false positives and false negatives | 18 |
| B8 offset (autocorrelation) | central lobe wins; direction unrecoverable as written | 18 |
| B8 Wiener DC gain | (1+a)/((1+a)²+0.015): flat 150 → 121. Matches the additive model; record it | 18 |
| B9 `score` / candidate count | normalised to the clip maximum, so always fires | 17 |
| B9 radii and coordinates | fixed rectified pixels; differ per engine; not mapped to source | 17 |
| `motion_profile` (browser) | static scene reads ROTATIONAL_PAN | 19 |
| `blockiness_index` | no off-grid baseline; measured after perspective warp destroys the grid | 19 |
| B2 divergence | hypot of two partials + magnitude; Sobel unscaled | 25 |
| B10 EMA bands | per-frame coefficients, no Hz | 26 |
| B7 covariance | per frame; not comparable across frames | 28 |
| Browser RPCA | rank fixed at 5 for >60 frames; 10 iterations, no convergence report; absolute Jacobi threshold | 21, 39 |
| Browser residual scale | `sMax` samples with stride 4 over 3-channel data | 21 |
| Server RPCA sketch-and-lift | structure sound; with ≤6 frames rank can equal T, so residual is ~0 | 21 |
| Browser RAM estimate | MJPEG width unknown, guessed 640; B4 and composite copies uncounted | 38 |

---

## Phase 0: Harness

### Task 0: Test harness and baseline

**Files:** Create `tests/conftest.py`, `tests/js/harness.mjs`, `tests/test_smoke.py`, `tests/README.md`.

**Interfaces — Produces:**
- pytest fixtures `M` (imported module, GPU off, temporary CWD) and `client(M, tmp_path, monkeypatch)` (`TestClient` with `M.RUNS_DIR = tmp_path/"runs"`).
- helpers `write_video(M, path, n, fps, w=160, h=120) -> Path` and `run_job(client, video, branches, **run_fields) -> manifest` (analyze, run, read job; asserts `status == "completed"`).
- JS `loadWorker() -> context` (evaluates the `CV_WORKER_SOURCE` template) and `loadPage(...names) -> context` (cuts named `function` / `const` declarations out of the page script by brace matching).

- [ ] **Step 1:** With owner authorization, commit the current tree as the audit baseline (exclude `runs/`, `__pycache__/`).
- [ ] **Step 2:** Write the fixtures. `loadWorker` is:

```js
const h = fs.readFileSync('index.html', 'utf8');
const a = h.indexOf('const CV_WORKER_SOURCE = `') + 'const CV_WORKER_SOURCE = `'.length;
let i = a; while (h[i] !== '`') { if (h[i] === '\\') i++; i++; }
const src = vm.runInNewContext('`' + h.slice(a, i) + '`');
const ctx = { console, performance, self: { postMessage() {} }, postMessage() {}, navigator: {} };
vm.createContext(ctx); vm.runInContext(src, ctx);
```

- [ ] **Step 3:** Smoke tests: `M.APP_VERSION == "0.9.3"`; `run_job(..., ["B9_LENS_GLINT"])` completes; `loadWorker().runLensGlintDetector` is a function.
- [ ] **Step 4:** Run `uv run --with pytest --with httpx --with fastapi --with uvicorn --with python-multipart --with opencv-python-headless --with numpy --with scipy --with pillow --with pydantic pytest tests -q` and `node --test tests/js/`. Expected: all pass. Record both commands in `tests/README.md`.
- [ ] **Step 5:** Commit `test: add python and page test harness`.

Every task below follows the same cycle: write the named test, run it and see it fail, implement, run the whole suite and see it pass, add the CHANGELOG line, commit.

---

## Phase 1: Evidence integrity and safety

### Task 1 (P0 [C]): Stale upload buffer mixes files

**Files:** `index.html` `handleFileUpload` 4643-4821; import at ~4476, ~4783.

**Defect:** `state.uploadedBuffer` and `uploadedProbe` are never cleared on a new upload. A file over 64 MB sets no buffer, so `state.uploadedBuffer || await file.arrayBuffer()` (MJPEG and video-probe-failure paths) returns the previous file's bytes, shown under the new file's SHA-256. Images also keep the previous video's probe, which feeds `source_fps` into the manifest. Artifacts, manifest and ROI from the old file survive.

**Interfaces — Produces:** `resetUploadState(): number` (clears buffer, probe, sha, artifacts, manifest, ROI, run id; returns the new `state.uploadGeneration`). Every `await` in upload/import compares against it and returns when stale.

- [ ] Test `tests/js/upload_state.test.mjs`: populate a fake state, call `resetUploadState()`, assert `uploadedBuffer`, `uploadedProbe`, `manifest`, `roiQuad`, `pythonRunId` are `null`, `artifacts` is `[]`, generation increased by 1.
- [ ] Implement; call it first in `handleFileUpload` and in the synthetic generator (~3670). Cancelled import must leave a consistent empty state.
- [ ] Verify, commit `fix: reset upload state between sources`.

### Task 2 (P0 [C]): Results attributed to a file loaded mid-run

**Files:** `index.html` `runSelectedBranches` 5470-5675 (manifest at 5610).

**Defect:** the manifest reads `state.uploadedSha`, file name and probe when the run ends. Upload and demo stay enabled during a run. Also `clearArtifactsAndRevokeUrls` runs before success, so a failed run leaves stale Results and manifest.

**Interfaces — Consumes:** `state.uploadGeneration` (Task 1). **Produces:** `snapshotSource() -> {sha256, fileName, fps, fpsOrigin, generation}`.

- [ ] Test: `snapshotSource()` then mutate state; snapshot unchanged.
- [ ] Take the snapshot at run start, build the manifest only from it, abort on generation change, disable file input and demo while running, replace old artifacts only after success.
- [ ] Verify, commit.

### Task 3 (P0 [C]): FNV-1a stored as `sha256`

**Files:** `index.html` `computeSha256Hex` 1210-1224.

**Defect:** without `crypto.subtle` (any plain-HTTP LAN address) a 32-bit FNV value with suffix `_non_crypto_fallback` becomes `source_sha256`, artifact hashes and `CHECKSUMS.sha256`. A correct incremental SHA-256 already exists at 1241.

- [ ] Test: with `window = {}`, `computeSha256Hex(bytes)` equals Node's SHA-256 for 0, 64 and 1000 bytes.
- [ ] Replace the fallback with `createSha256Stream`; delete the FNV code; record `hash_impl` in the manifest environment.
- [ ] Verify, commit.

### Task 4 (P0 [R]): Any web page can read and delete evidence

**Files:** `MirrorLab.py` `DEFAULT_CORS_ORIGINS`, `_initial_cors_origins`, `api_token_guard`, `main`.

**Defect:** origin `null` is allowed by default and no token is required. A sandboxed iframe on any site has origin `null` and can list, download and delete runs on localhost. There is no `Host` check (DNS rebinding). `/api/analyze` accepts cross-site multipart posts with no preflight. With `uvicorn MirrorLab:app`, the 401 also lacks CORS headers.

**Decision for the owner:** this removes direct `file://` use of Python mode unless a flag is passed. **Produces:** flag `--allow-file-origin`.

- [ ] Test `tests/test_security.py`: with `Origin: null` or `https://evil.example`, `GET /api/runs` has no `access-control-allow-origin` and `POST /api/analyze` and `DELETE` return 403; `Host: attacker.example` returns 400 on a loopback bind; same-origin works; a 401 carries CORS headers for an allowed origin.
- [ ] Drop `null` from defaults; add `TrustedHostMiddleware` for loopback binds; reject non-GET requests whose `Origin` is present and not allowed; add CORS last so it is outermost.
- [ ] Update CLAUDE.md and README. Verify, commit.

### Task 5 (P0 [C]): Disk quota deletes old evidence

**Files:** `_enforce_runs_disk_quota`, `api_analyze`, argparse.

**Defect:** with a quota set, each upload removes the oldest runs including their source media. The UI only logs it afterwards.

**Produces:** flag `--quota-action refuse|prune`, default `refuse` (HTTP 507 naming usage and limit).

- [ ] Test: quota below current usage → upload returns 507 and the existing run directory still exists; with `prune`, behaviour is as today.
- [ ] Implement; write a `runs/deletions.log` line for every delete (quota or API).
- [ ] Verify, commit.

### Task 6 (P0 [R]): Bundle re-blesses tampered artifacts

**Files:** `_build_evidence_bundle_zip`, `_write_bundle`, `execute_job` (run manifest).

**Defect:** CHECKSUMS are computed from current bytes and never compared with the manifest. The bundle omits `source_integrity.json` and earlier jobs' manifests (the run manifest is overwritten). Manifest `rel_path` values do not match archive paths. B5's unstamped `windowseat_clean_internal.png` sits outside the manifest.

- [ ] Test: overwrite an artifact → `GET bundle.zip` returns 409 naming it. Intact run → every manifest hash matches its archive entry, `source_integrity.json` and `manifest.sha256` are present, and `?include_source=1` adds the source.
- [ ] Verify each `sha256` / `video_sha256` before writing; store archive paths equal to `rel_path`; include all `02_jobs/*/manifest.json`; list `clean_path` in the manifest with its hash and tier EXPLORATORY.
- [ ] Verify, commit.

### Task 7 (P1 [R]): Server manifest lacks provenance; false metric

**Files:** `execute_job` manifest block (~5081-5160), `run_b1_homography_rpca`.

**Defect:** no `fps_source`, `start_frame`/`end_frame`, frame indices, decoder, source dimensions, weight hashes or job log. `unverified_edge_fraction` is `0.0` when B6 never ran.

**Produces:** `manifest["decode"] = {decoder, fps, fps_source, frame_count, selected_frame_indices, start_frame, end_frame, width, height, rectified_size}`; `manifest["log"]`; metrics are `null` when not computed; `run_b1_homography_rpca` returns decode metadata as a sixth value.

- [ ] Test: frame-range job 5..24 → `decode.selected_frame_indices == list(range(5, 25))`, `fps_source == "container"`, `metrics["unverified_edge_fraction"] is None`.
- [ ] Implement; frontend shows "not computed" for null. Verify, commit.

### Task 8 (P1 [C]): Browser manifest lacks provenance and video hashes

**Files:** `index.html` `registerArtifact` 1481, manifest 5610-5660, `downloadSwgdeEvidenceBundle` 6410.

**Defect:** only still PNGs are hashed. No import scope/step/width, decode or rectified size, frame indices or times. CHECKSUMS names `<id>.png` but the contact sheet downloads under another name, so verification fails. The manifest itself is not hashed. `source_mode` and B6 `0` default have the same problem as Task 7.

**Consumes:** `snapshotSource` (Task 2). **Produces:** pure `buildBrowserManifest(input) -> object`, `artifactFileName(id) -> string` used by every download and by CHECKSUMS.

- [ ] Test: given a fixed input, the manifest has `decode.width`, `decode.frame_indices`, `import_options`, null unverified fraction without B6, and each video artifact has `frames_sha256` (incremental hash over raw frame bytes in order); CHECKSUMS names equal `artifactFileName`.
- [ ] Implement; add `manifest.sha256` to the export. Verify, commit.

### Task 9 (P1 [C]): Exports leave no record

**Files:** `api_export_window_video`, `export_selected_window_video`; `index.html` export functions (~5290-5430, ~6300-6345).

**Defect:** window clips and WebM exports have no sidecar; the server hash appears only in the UI log.

- [ ] Test: export returns `record_url`; `01_exports/<name>.json` holds source sha256, ROI, frame indices, fps and fps_source, rectify/mask flags, output sha256.
- [ ] Implement; browser downloads the same JSON beside each WebM. Verify, commit.

---

## Phase 2: Frame-accurate decoding and timing

### Task 10 (P0 [R]): Long clips decoded by random seek

**Files:** `decode_media_frames` (~2269-2309).

**Defect:** when `last_idx > 2500` and `last_idx - start_f > 2500` neither sequential branch runs; the `emit.count == 0` fallback seeks every index. This is the B-frame drift the code claims to avoid, on any clip over ~83 s at 30 fps.

- [ ] Test: 2700-frame video, frame number drawn as a binary block code; count `VideoCapture.set` calls (wrap the class); `autofit`, 30 frames → 0 calls and decoded codes equal `selected_frame_indices`.
- [ ] One sequential grab loop for every span (seek to `start_f` only when verified, as now). Keep per-index seek only after a sequential failure, and record `seek_fallback: true`. Verify, commit.

### Task 11 (P0 [R]): Silent frame loss

**Files:** `decode_media_frames`, `_extract_mjpeg_from_buffer`, `index_mjpeg_slices`, `extract_frames_via_ffmpeg`.

**Defect:** a failed `grab` breaks out quietly; undecodable JPEGs and frames under 32 px are skipped; the 50 000-slice cap is silent; meta keeps the container's frame count.

**Produces:** meta keys `planned_count`, `missing_indices: list[int]`, `decode_complete: bool`.

- [ ] Test: MP4 cut to 55% → `decode_complete is False`, `missing_indices` non-empty, job log and manifest contain a warning. Intact file → `True`.
- [ ] Implement; UI shows a persistent warning. Verify, commit.

### Task 12 (P1 [C]): Timestamps assume constant frame rate

**Files:** `decode_media_frames`, `finish_analysis` (`frame_times`), range conversion from seconds.

**Defect:** every time is `index / fps`; VFR is neither used nor flagged.

**Produces:** meta `frame_times_sec: list[float]` from presentation timestamps (`CAP_PROP_POS_MSEC`, ffprobe `pts_time` fallback) and `vfr: bool` (any interval differs from the median by more than 10%).

- [ ] Test: build with `ffmpeg -f lavfi -i testsrc=rate=30:duration=2 -vf "setpts='if(lt(N,30),N/30,1+(N-30)/10)/TB'" -fps_mode vfr vfr.mp4`; assert `vfr` and `abs(frame_times_sec[45] - 2.5) < 0.05`.
- [ ] Use those times for range selection, preview times and manifest. Verify, commit.

### Task 13 (P0 [R]): High-fps output written at 15 fps

**Files:** `H264Writer.__init__`.

**Defect:** any rate above 120 is replaced with 15, although inputs up to 240 are accepted.

- [ ] Test: ffprobe `r_frame_rate` of a 240 fps write is `240/1`; `H264Writer(p, float("nan"))` raises `ValueError`.
- [ ] Accept 0.1–1000; raise otherwise. Verify, commit.

### Task 14 (P0 [C]): Browser import drops frames silently

**Files:** `decodeHtml5VideoFramesRange` 4015-4230, `indexMjpegSlicesInBrowser`.

**Defect:** frames are captured from real-time playback with `requestVideoFrameCallback`, which skips frames on a slow device; `presentedFrames` is ignored; the 3.5 s stall watchdog resolves as success; budget and 5000-frame caps and failed JPEG decodes are silent; the seek fallback spreads samples (autofit) while the UI says "step"; the first frame of a range can be missed.

**Produces:** `summarizeImport(planned, captured) -> {complete, missing, reason}`.

- [ ] Test: planned 0..9, captured without 4 → `{complete:false, missing:[4]}`.
- [ ] Capture by seeking to each planned time (or WebCodecs where available) instead of playback; surface shortfall in UI and manifest; never change sampling mode silently.
- [ ] Verify on a real device with a frame-numbered clip: captured numbers equal planned. Commit.

### Task 15 (P1 [C]): Framerate provenance and range handling

**Files:** `probeHtml5VideoMetadata` 3868-3946, `describeFpsForFile` ~1366, range conversion ~4540, MJPEG fallback ~4581.

**Defect:** a failed measurement returns the default 30, labelled "measured". The video-probe-failure MJPEG path ignores the chosen range. `frame_range` converts to seconds with the target fps, not the source fps.

- [ ] Test: probe result with no measurement → `fpsSource === 'assumed_default'`; `frameRangeToSeconds(30, 60, 30) == [1, 2]` regardless of target fps.
- [ ] Implement. Verify, commit.

### Task 16 (P1 [C]): WebM export changes timing

**Files:** `recordFramesToVideoDownload` 1540-1600.

**Defect:** fps clamped to 5–30, so a 60 fps clip plays at half speed; timing also depends on device speed; frames can be dropped.

**Produces:** `planRecorderTicks(frameCount, fps) -> {recorderFps, frameForTick: number[]}`.

- [ ] Test: for 60 and 240 fps, `frameForTick.length / recorderFps` is within 1% of `frameCount / fps`.
- [ ] Implement, or encode with WebCodecs using explicit timestamps; label viewing exports "not evidentiary". Verify, commit.

---

## Phase 3: Detector, metric and algorithm correctness

### Task 17 (P0 [R]): B9 always flags lenses

**Files:** `run_b9_lens_glint`; worker `runLensGlintDetector` (3003-3110).

**Defect:** scores are divided by the clip maximum, so the top pixel is 1.0 and passes any threshold. Saturated colour alone raises the score. Radii are fixed rectified pixels, so the two engines look for different physical sizes, and coordinates are not mapped to the source frame.

**Produces:** candidate `{x, y, radius, score, z, source_xy}`; `z = (raw - median) / (1.4826·MAD)` of the raw score map.

- [ ] Test (both engines): noise clip → 0 candidates; same clip with a dark ring and bright 3 px centre → exactly 1 within 4 px; `source_xy` maps back through the inverse homography.
- [ ] Accept only `z >= 8` and raw contrast ≥ 12 levels (tune on the two tests, then on real positives); chroma may not be the only term; scale radii by rectified width / 440. Verify, commit.

### Task 18 (P0 [R]): Ghost detection and deconvolution

**Files:** `compute_ghosting_metrics`, `_estimate_ghost_offset_2d`, `run_b8_ghost_deconv`; worker `estimateGhostOffset2dPy` (2303-2378) and the pre-analysis ghost check.

**Defect:** the autocorrelation central lobe dominates the 4–24 px ring, so blurred scenes "detect" a ghost at 4 px and real ghosts are missed. Autocorrelation is symmetric, so the estimator cannot tell +d from -d yet always returns dx ≥ 0; the wrong sign adds a second ghost. Auto mode applies a filter even with no evidence and reports `auto_detected: true`. The browser pre-analysis searches horizontal lags only.

**Produces:** `estimate_ghost(frame) -> {dx, dy, confidence, direction_ambiguous} | None`, used by pre-analysis and B8 in both engines. B8 with `None` emits no output and logs why.

- [ ] Test (both engines, identical fixtures): textured image, ghost 0.35 at (12,6), (-12,6), (18,0) → exact signed offset; blurred and textured images without ghost → `None`.
- [ ] Algorithm: autocorrelate a whitened/Laplacian image; candidate must be a strict local maximum with prominence over the median at the same radius; average over ≥8 frames; pick the sign whose deconvolution gives the sparser gradient (lower L1/L2), else set `direction_ambiguous`.
- [ ] Record confidence, `mean_level_change` (the filter lowers flat levels by ~19% at a=0.22) and label manual vs automatic. Verify parity within 3/255, commit.

### Task 19 (P1 [C]): Pre-analysis metrics

**Files:** `runBrowserPreAnalysis` 5127-5243; `finish_analysis`; `detect_mirror_quad`.

**Defect:** browser motion profile is a first/last red-channel difference and labels static scenes `ROTATIONAL_PAN`; stale values survive an empty ROI. Blockiness has no baseline and runs after warping. A failed quad detection returns an 8% inset presented as detected.

- [ ] Test: identical frames → `STATIC`; `roi_source == "default_inset"` for a blank frame; blockiness is null on the warped crop path and > 1 ratio on an 8×8-quantised source frame, ~1 on a clean one.
- [ ] Measure blockiness as on-grid / off-grid difference on the source ROI; browser reports `UNKNOWN` when it cannot estimate. Verify, commit.

### Task 20 (P1 [C]): Edge-disagreement metric

**Files:** `_coherence_frame`, `run_b6_uncertainty`; worker `computeUncertaintyMapRgba` 2865-2903.

**Defect:** a per-image-normalised Sobel difference is called "Coherence vs Hallucination". It compares against already enhanced B1 output, checks one candidate only, and has no misalignment handling.

- [ ] Test: identical images → 0; unsharp-only candidate < 0.02; candidate with a drawn non-existent rectangle > its area fraction / 4.
- [ ] Use unenhanced stabilised frames as reference; one result per candidate branch; rename to "edge disagreement (heuristic)" in titles and manifest. Verify, commit.

### Task 21 (P0 [C]): Enhanced pixels presented as separation and fed downstream

**Files:** `run_b1_homography_rpca` `render`; `execute_job` branch inputs; worker 3235-3305, `applyLocalContrastLift` ~2175, `rpcaChannelAdaptive` ~2088.

**Defect:** "RPCA Low-Rank Transmission" is 0.45·L + 0.55·darkest-45% mean, then CLAHE (server) or a per-frame percentile stretch (browser, per channel, so colours shift). B3, B4, B5, B7 and B9 consume it. Colour and glint analysis therefore run on altered pixels. Browser rank is fixed at 5, convergence is not reported, and `sMax` samples every 4th float of 3-channel data.

**Produces:** artifacts `b1_rpca` (pure L), `b1_display` (enhanced, tier EXPLORATORY); B7/B9 take stabilised frames; `metrics.residual_scale`, `metrics.converged`, `metrics.iterations`.

- [ ] Test: static scene plus moving overlay → `b1_rpca` within 3/255 of the static scene; B7 and B9 receive frames equal to the stabilised store; fewer than 8 frames → warning that separation is not meaningful.
- [ ] Implement in both engines. Label the residual "sparse residual (reflections and moving objects)". Verify, commit.

### Task 22 (P1 [R]): Browser stabiliser

**Files:** worker `estimateFrameTranslation` 1833-1866; artifact titles that say "Homography".

**Defect:** integer translation only, radius 10, always to frame 0; larger motion returns a wrong shift silently; refinement errors are compared across different sample strides.

**Produces:** `{dx, dy, residual, reliable}`.

- [ ] Test: shifts 3, 9, 16, 40 recovered exactly; unrelated image → `reliable:false`.
- [ ] Coarse-to-fine pyramid with sub-pixel fit, one sample set per level; count unreliable frames in metrics; title says "translation". Verify, commit.

### Task 23 (P1 [C]): Server registration failures

**Files:** `_B1Aligner`.

**Defect:** ORB failure falls back to the initial homography with only a total count; unregistered frames enter median and RPCA. Frame 0 is always the reference, so a dark or blurred first frame disables registration.

- [ ] Test: first frame black, rest shifted → `orb_registered_frames >= n-2` and `metrics.alignment.unregistered_indices == [0]`.
- [ ] Choose the sharpest of the first 30 frames as reference; record unregistered indices and exclude them from RPCA statistics. Verify, commit.

### Task 24 (P1 [C]): Browser resolution

**Files:** `computeRectifiedDimensions` 1688; import width default 560; analysis-resolution control.

**Defect:** all browser analysis is capped at 440×340 and import defaults to 560 px wide. Neither is recorded; the analysis-resolution setting affects only Python.

**Produces:** `computeRectifiedDimensions(quad, caps = {w, h})`.

- [ ] Test: a 1920×1080 quad with `native` caps yields 1920×1080.
- [ ] Honour the setting with the RAM gate; default import to source width when it fits; record scale; show it on screen. Verify, commit.

### Task 25 (P1 [C]): B2 flow products

**Files:** `run_b2_optical_flow`; worker `computeOpticalFlowDivergence` 2772-2863.

**Defect:** `hypot(du/dx, dv/dy) + 0.25·|flow|` is called divergence; Sobel output is not scaled by 1/8; no units or statistics. Browser flow is single-scale Lucas–Kanade, which fails past ~1 px. A RAFT out-of-memory error fails the job.

**Produces:** `flow_divergence(flow) -> du/dx + dv/dy`; metrics `median_px_per_frame`, `p99_px_per_frame`, `px_per_second`.

- [ ] Test: pure translation → |div| < 0.01; radial field `u = 0.02(x-cx), v = 0.02(y-cy)` → 0.04 ± 0.002; browser recovers a 5 px shift within 0.5 px.
- [ ] Separate magnitude and divergence maps with legends; pyramidal LK in the worker; RAFT falls back to Farneback and records it. Verify, commit.

### Task 26 (P1 [C]): B10 temporal bands

**Files:** `run_b10_temporal_amp`; worker `runTemporalMicroAmplifier` 3112-3160.

**Defect:** fixed per-frame EMA coefficients mean the passband moves with fps and frame step. Without spatial filtering the gain amplifies sensor noise. No flicker frequency is reported.

**Produces:** band edges in Hz, `alpha = 1 - exp(-2π·fc/fps_eff)`; metrics `band_hz`, `dominant_hz`, `nyquist_hz`.

- [ ] Test: a 2 Hz flicker at 15 and at 60 fps gives amplified amplitudes within 10% and `dominant_hz == 2 ± 0.2`; a band above Nyquist is refused.
- [ ] Spatially blur the delta before gain; rename from "Eulerian" unless a pyramid is added. Verify, commit.

### Task 27 (P1 [C]): B4 temporal contamination

**Files:** `run_b4_multiframe_sr`; worker `runB4MultiFrameSRVideoPy` 2483, `runB4WebGpu` 2519.

**Defect:** a median of up to 45 frames from the whole clip is blended 40% into every frame, so objects from other times appear. There is no sub-pixel registration, so it is denoising plus upscaling, not super-resolution. The title says 2× even when the 2560×1440 cap gives 1.33×. Input is the enhanced B1 output (Task 21).

- [ ] Test: moving bright square → pixels where the square is absent stay within 3/255 of that frame's background; engines within 3/255; title shows the real scale.
- [ ] Blend background only where |frame − background| is below 3× the noise estimate. Verify parity, commit.

### Task 28 (P1 [C]): Flicker from per-frame normalisation

**Files:** `apply_msrcr`, `_spectral_chroma_frame`; worker retinex, stretch and D-stretch.

**Defect:** percentiles and covariance are recomputed per frame, so brightness and colour change when unrelated content changes. "MSRCR" has no colour restoration. Retinex adds 1 twice before the log.

- [ ] Test: two frames identical except one bright patch → pixels outside the patch differ by ≤1.
- [ ] Fit statistics once from sampled frames and apply to all; record them in metrics; rename to MSR. Verify, commit.

### Task 29 (P1 [C]): Honest labels

**Files:** `BRANCH_METHODS_PYTHON`, `ENGINE_NOTES`; `BRANCH_METHODS_BROWSER`, worker output titles, browser manifest notes, UI copy.

**Defect:** browser B3 is titled with a Retinexformer checkpoint though no model runs; browser B5 is a luminance-gain heuristic titled WindowSeat (with a brightness step at 155 that bands). B6, B7, B9, B10 have no method string. Engine notes claim only B1, B2, B3, B5 differ; B6, B7, B9 and B10 differ too. The checkpoint selector and "GPU Retinexformer" text show in browser mode.

- [ ] Test: every branch in `KNOWN_BRANCHES` except the two report outputs has a method string in both tables; no browser title contains `.pth` or `WindowSeat`.
- [ ] Rename, fix the B5 discontinuity, hide model controls in browser mode. Verify, commit.

---

## Phase 4: Integration and robustness

### Task 30 (P0 [C]): Engine switch

**Files:** `setEngineMode` 6547, `runSelectedBranches` 5492-5501, `applyPythonAnalyzeResponse` 4822-4901, export path ~5330, auto-upload ~6605.

**Defect:** browser→Python: the run uploads first, then the server's auto ROI replaces the user's ROI and trim is reset, so the analysis covers a different region. Python→browser: lossy preview JPEGs are analysed but attributed to the original file's SHA-256. Python mode with no file falls through to the browser engine on synthetic data.

**Produces:** `uploadForRun({preserveRoi: true, preserveTrim: true})`.

- [ ] Test: with a user ROI and trim, after `applyPythonAnalyzeResponse(data, name, {preserve})` both are unchanged (scaled to preview size).
- [ ] Preserve selections; block browser runs on preview frames (require local re-import); refuse Python runs without a source. Verify, commit.

### Task 31 (P1 [C]): Comparator fidelity

**Files:** result decoding in `runPipelineOnPythonBackend` ~5761-5800, `drawArtifactFrameToOffscreen` 6152, `renderCompareWipe` 6214.

**Defect:** server videos are re-decoded by real-time playback (Task 14 losses), errors are swallowed by empty `catch`, unequal lengths wrap with `%` and desynchronise, and the loupe ignores `bannerH`, so coordinates are wrong on stamped outputs.

- [ ] Test: index 12 of a 10-frame artifact clamps to 9; loupe mapping subtracts `bannerH`.
- [ ] Use the seek-based decoder of Task 14, log failures, show frame counts per side. Verify, commit.

### Task 32 (P2 [R]): B5 subprocess

**Files:** `run_b5_windowseat`.

**Defect:** stdout/stderr pipes are not drained while polling, so a progress bar deadlocks the child and the job fails after 300 s. Only the first 24 frames are processed, undisclosed, so B6 covers 24 too.

- [ ] Test: fake script writing 300 KB to stderr then one PNG completes within 10 s; 40-frame input records `metrics.frames_processed == 24`, `frames_available == 40`.
- [ ] Redirect output to files in the branch directory; make the cap a parameter and state it in the title; make timeout scale with frames. Verify, commit.

### Task 33 (P2 [S]): Queued jobs occupy the request thread pool

**Files:** `api_run`, `execute_job`.

**Defect:** each queued job waits on the semaphore inside Starlette's thread pool (40 threads), which also serves health, status and cancel.

- [ ] Reproduce: hold the semaphore, queue 45 jobs, require `GET /api/health` within 2 s. If it passes, close this task.
- [ ] Run jobs on a dedicated `ThreadPoolExecutor(max_workers=max_concurrent_jobs)`; cap the queue (429). Verify, commit.

### Task 34 (P2 [C]): Uncancellable waits

**Files:** `VulkanHelper._request/_read_exact`, `extract_frames_via_ffmpeg`, browser Python-mode upload.

**Defect:** GPU helper reads have no timeout (a driver hang stalls the job forever); ffmpeg fallback blocks up to 180 s; no cancel during upload.

- [ ] Test: a fake helper that never replies raises within 20 s and B4 finishes on CPU; cancel during a fake slow ffmpeg ends the job within 2 s.
- [ ] Use `select` with deadline, `Popen` polling and an `AbortController`. Verify, commit.

### Task 35 (P2 [C]): WebGPU failure handling

**Files:** worker `runB4WebGpu`, `webGpuB4SelfTest`, `params.gpu_mode` ~3355.

**Defect:** no error scopes, so validation or out-of-memory errors yield black frames read back as results; the self-test only covers 40×30; `gpu_mode` is read but never set and has no control.

- [ ] Test with a mock device that reports a scope error → CPU fallback used and recorded.
- [ ] Add error scopes, a full-size self-check on the first frame and a GPU toggle. Verify, commit.

### Task 36 (P2 [C]): UI state

**Files:** `importSessionProfile` 6470, `syncApiUrlInput`, `dragging/trim` handlers.

**Defect:** profile import does not validate ROI, sampling mode or version; typing in the API URL drops the run id on each keystroke; histogram and pre-analysis do not follow trim or playback though labelled live; keyboard I/O shortcuts stay active on the Results tab.

- [ ] Test: a crossed ROI or unknown `sampling_mode` is rejected with a message.
- [ ] Validate with `isQuadConvexAndValid`, reset run id on `change` only, scope shortcuts. Verify, commit.

### Task 37 (P2 [C]): Field report

**Files:** `build_contact_sheet`; `buildContactSheetImageData` 5248, `downloadContactSheet`.

**Defect:** sheets carry no run id, source hash, time or engine; the browser fallback includes only six panels and stretches them.

- [ ] Test: sheet has a header band containing run id, source SHA-256, UTC time, engine and version; every still appears with aspect preserved.
- [ ] Implement both; add case-number and examiner fields to the manifest and header. Verify, commit.

### Task 38 (P2 [C]): RAM gates

**Files:** `evaluateRamGate` 4282, `updateImportModalEstimates`, run gate.

**Defect:** MJPEG probe reports width 0, so 640 is assumed; B4 4× pixels, composite canvases and multiple B1 videos are under-counted.

- [ ] Test: `jpegDimensions(bytes)` reads SOF size; a 1920×1080 MJPEG estimate is ≥9× the 640×360 one.
- [ ] Read dimensions from the first slice; count per-branch outputs by their real sizes. Verify, commit.

---

## Phase 5: Performance

### Task 39 (P3 [C]): Hot paths

Measure first; change only what the measurement supports. No output may differ (parity tests from Phases 3-4 stay green).

- [ ] Add `tests/bench.py` and `tests/js/bench.mjs` timing B1, B2, B4, B6, B8 on a 120-frame 720p synthetic clip; record a baseline table in `CHANGELOG.md`.
- [ ] Worker: cache the B8 Wiener filter per size; reuse B2 integral buffers; make the Jacobi stop relative to the matrix norm; replace B6 full-sort percentile with a histogram.
- [ ] Page: cache the ROI mask and loupe canvas; do not decode server MP4s into ImageData until viewed.
- [ ] Server: compute the `dstretch` covariance in float32 chunks; benchmark the two whole-file hashes per job on a 2 GB source and keep both (they are the integrity check).
- [ ] Re-run the benchmarks, record before/after, commit.

---

## Execution notes

- Order: 0, then 1-6, 10, 11, 13, 14, 17, 18, 21, 30 (all P0), then P1, P2, P3.
- Same-file conflicts are certain (`index.html`, `MirrorLab.py`): implement sequentially, not in parallel.
- Outputs made with 0.9.3 by B8 auto, B9, browser B3/B5, the browser engine after an engine switch, or any clip over 2500 frames should be re-checked before being relied on.
