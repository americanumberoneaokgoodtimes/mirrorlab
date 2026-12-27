@AGENTS.md

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

MirrorLab Forensic Optical Workbench: a tool for examining two-way mirrors and reflections in video. It has two main parts, each a single large file, and there is no package manifest or linter config. Small side builds: the inlined CSS (`tailwind/rebuild.sh`) and the optional Vulkan helper (`gpu/build.sh`).

- `index.html` (~13.3k lines): the whole frontend (inlined Tailwind build, vanilla JS in one IIFE). It also contains a complete **in-browser CV engine**.
- `MirrorLab.py` (~9.6k lines): an optional FastAPI backend (`APP_VERSION = "0.9.3"`).

Versioning convention: releases are tracked in git, and files are edited in place (up to 0.9.2 each release was a new `serverNNN.py` copy). Keep `APP_VERSION` in the backend and frontend (`'0.9.3-browser'`, plus the `<title>` and header badge) in sync when bumping.

## Running

```bash
# CPU baseline
uv run --with fastapi --with uvicorn --with python-multipart --with opencv-python-headless \
  --with numpy --with scipy --with pillow --with pydantic python MirrorLab.py --host 127.0.0.1 --port 8000
# Missing core packages are installed automatically when `MirrorLab.py` is run as a script (into `.mirrorlab-venv` if the system Python is externally managed); `--no-auto-install` / `MIRRORLAB_AUTO_INSTALL=0` turns that off. GPU extras (RAFT flow, Retinexformer): add --with torch --with torchvision --with einops --with huggingface-hub
```

`GET /` serves `index.html` from the script's directory, so open http://127.0.0.1:8000. You can also open `index.html` directly as a file (the backend refuses origin `null` unless started with `--allow-file-origin`).

CLI flags: `--runs-dir` (default `./runs`, relative to the CWD and not to the script), `--api-token`, `--max-concurrent-jobs`, `--max-runs-gb`, `--quota-action refuse|prune`, `--cors-origins`, `--allow-file-origin`, `--insecure-no-token` (a non-loopback `--host` is refused without a token unless this is given). Matching env vars: `MIRRORLAB_API_TOKEN`, `MIRRORLAB_MAX_RUNS_GB`, `MIRRORLAB_QUOTA_ACTION`, `MIRRORLAB_CORS_ORIGINS`, `MIRRORLAB_DISK_RESERVE_GB` (free space kept back on the runs volume, default 2 GB; uploads, runs and exports that would eat into it get HTTP 507). External model code is found through `MIRRORLAB_RETINEXFORMER_DIR` / `MIRRORLAB_WINDOWSEAT_DIR`, or through `Retinexformer/` and `windowseat-reflection-removal/` next to the script. ffmpeg/ffprobe are optional; the code falls back to OpenCV and a pure-Python MJPEG slicer.

Tests live in `tests/` (pytest) and `tests/js/` (`node:test`, which loads page functions and the CV worker from `index.html`):

```bash
OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q -p no:cacheprovider
node --test --test-timeout=300000 tests/js/
```

Node cannot show browser-only failures. A headless Chromium from Playwright's cache can be driven over the DevTools protocol (launch with `--remote-debugging-port`, use `DOM.setFileInputFiles` and clicks; page state is inside a closure).

## Architecture

**Two engines, one pipeline.** `state.engineMode` in the frontend is `'browser'` or `'python'`. Each analysis branch exists **twice**: as JS in the worker script held in `<template id="cv-worker-template">` in `index.html` (read into `CV_WORKER_SOURCE`; it runs in a Blob Web Worker; see `runCvPipelineInWorker`; no `</script` inside it) and as Python `run_bN_*` functions in the backend. If you change a branch's algorithm or params, decide whether the other engine needs the same change. A new branch also needs its place in `StabilisedBranch`/`COMPARISON_PRIORITY`/`COMPARISON_EXCLUDED` and both method tables (`tests/test_branch_parity.py` checks). Branch IDs (`KNOWN_BRANCHES`): B1 homography+RPCA, B2 optical flow, B3 Retinexformer, B4 multi-frame SR, B5 WindowSeat (exploratory, VRAM-gated, banner-stamped), B6 uncertainty, B7 spectral chroma, B8 ghost deconv, B9 lens glint, B10 temporal amp, B11 dark envelope (low percentile), B12 near-IR / chroma isolation (both engines, shared fixtures), plus `OUT_CONTACT_SHEET` / `OUT_COMPOSITE_VID`.

**Backend flow:**
1. `POST /api/analyze` (multipart upload) streams the upload to `runs/<UTC ts>_<8hex>/00_source/`, hashing SHA-256 along the way and recording it in `runs/<id>/source_integrity.json`. Every job re-hashes the source at start and end (`check_source_integrity`), refuses to run on a MISMATCH, and records the result in the manifest's `source_integrity`. It decodes the preview frames (`decode_media_frames`; no frame cap, only `ram_gate`), auto-detects the mirror ROI quad and returns previews. `reimport_range` and `reanalyze_roi` re-slice the stored source without re-uploading. `export_window_video` writes to `01_exports/`.
2. `POST /api/run` queues `execute_job` as a BackgroundTask. Jobs live in the in-memory `JOBS` dict behind `JOBS_LOCK`, and `JOB_SEMAPHORE` limits concurrency. They are lost on restart. B1 always runs first, because other branches consume its stabilized/RPCA output (`need_rpca`). Cancellation is cooperative: `_check_cancelled` raises `JobCancelledError` and has to be called inside long loops.
3. The Historic Viewer tab reads stored runs through `GET /api/runs`, `/api/runs/{id}/files`, `/api/runs/{id}/source/{name}` (the only route that hands out `00_source/`; the generic artifact route refuses it) and `/api/runs_root/{name}` (text records in the runs root). `video_info`/`video_frame` also decode the source, for codecs the browser cannot play.
4. Output goes to `runs/<run_id>/02_jobs/<job_id>/{branches,composites}/`. A provenance `manifest.json` (SWGDE-style, with SHA-256 per artifact and environment versions) is written to both the job dir and the run root. `GET /api/runs/{id}/bundle.zip` packages it.
5. The frontend polls `GET /api/jobs/{id}` and fetches artifacts through `GET /api/runs/{run_id}/{path}`.

**Security invariants to preserve:** `safe_run_dir` validates run IDs against `RUN_ID_RE`. Artifact paths are resolved and confined to the run root. The optional token is checked with `hmac.compare_digest`, from either the `X-MirrorLab-Token` or the `Authorization: Bearer` header. Uploads are capped at `MAX_UPLOAD_BYTES`. When a token is set, the frontend must fetch protected assets via `fetchProtectedAssetBlobUrl` and send `getApiHeaders()`.

**Frontend:** the single global `state` object holds everything. Settings persist to localStorage under `mirrorlab_v093_settings` (rename the key when bumping versions). Browser-mode imports decode with HTML5 `<video>` seeking or an in-browser MJPEG slicer. The import-range modal's sampling (`selectFrameIndices`, `sampling_mode` `'step'` vs `'autofit'`) mirrors the backend's `_select_frame_indices`.

## Gotchas

- Both engines re-hash the source at run start and end and isolate optional branches (`branch_errors`); B1 is fatal.
- Python times come from file timestamps for variable-frame-rate sources (`_variable_rate_timestamps`, `source_decode.timing_basis`); never compute a time as `index / fps` there.
- The comparator never holds a Python result video as raw frames: `art.videoFrames` is a frame reel (`makeFrameReel`) fed by `/api/runs/<id>/video_frame` (`VideoFrameServer`). `peek(i)` returns null until frame `i` is loaded and must never be substituted; code that draws a reel awaits `load(i)` first. Browser-engine artifacts are still plain arrays.
- There is no `/api/probe`. In Python mode the Import Modal probes metadata in the browser (`probeHtml5VideoMetadata`) and falls back to placeholder values when the codec isn't browser-decodable.
- `source_sha256` must cover the whole file. Large uploads in browser mode go through the incremental `createSha256Stream` / `computeSha256OfFileStreaming` (`crypto.subtle` can't stream). Never hash a prefix.
- B4 and B8 use the same method in both engines (`runB4MultiFrameSRVideoPy` / `deconvolveGhostWienerPy` in the worker mirror `run_b4_multiframe_sr` / `_deconvolve_ghost_wiener`; parity-tested within 3/255). Change both together. B1, B2, B3 and B5 differ per engine; every artifact carries `metrics.engine` and `metrics.method` (`BRANCH_METHODS_PYTHON` / `BRANCH_METHODS_BROWSER`), and manifests carry `engine_notes`.
- Framerate provenance is reported to the user, never silently assumed. The browser reads it from AVI (`strh`/`avih`) or MOV/MP4 (`mdhd`+`stts`) headers (`detectContainerFps`). Raw `.mjpg` has no framerate field, so the Import Modal says "No framerate constant in file" and lets the user choose (default 15). The choice is sent as `source_fps`/`source_fps_origin` to the backend, which uses it only when the container has none (`_resolve_client_fps`) and returns `fps_source` (`container`, `client_user`, `assumed_default`, ...). OpenCV's 25 fps for raw MJPEG is a demuxer default, not file metadata.
- RAM limits: browser mode budgets from `performance.memory`/`navigator.deviceMemory` (browsers cannot read free RAM) and refuses imports/runs that would not fit, with the reason and smaller-width/frame suggestions (`evaluateRamGate`, run gate in `runSelectedBranches`). The backend reads `/proc/meminfo` (`read_system_memory_gb`, exposed in `/api/health`) and `ram_gate` refuses `/api/analyze` with HTTP 413, or fails B1, above 80% of free RAM.
- Jobs are in memory only. A server restart loses them, and the frontend reports a 404 on poll as "job not found".
- Styling is a Tailwind v3 build inlined between the `TW-BEGIN`/`TW-END` comments in `index.html` (works offline; system font stacks, no webfonts). After adding or changing utility classes, run `sh tailwind/rebuild.sh` (needs npx); classes must appear as literal strings in the page to be included.
- On some Android/aarch64 CPUs the pip OpenBLAS crashes with "Illegal instruction" on mixed-dtype matmul (B1). `MirrorLab.py` sets `OPENBLAS_CORETYPE=ARMV8` itself on ARM Linux before importing numpy/cv2 (unless already set); keep that block above those imports.
- In Python mode the Import Modal calls `/api/health` itself (`refreshServerRamForImport`, on open and on Import) so the RAM check uses the server's current free memory; `pingPythonApi({auto:true})` skips the toast and auto-upload.
- **Streaming pipeline (backend):** never collect whole clips into lists or float stacks. Use the existing pieces:
  - **Decoders:** pass a `sink` to the decoders and they push frames one at a time. `PrefetchSink` overlaps decoding with the consumer.
  - **Stores:** intermediate clips are `FrameStore`s (uint8, in RAM or as memmapped scratch under `02_jobs/<job>/_scratch`). Create them via `MemoryPlanner.new_store`, which keeps ≤256 MB / ≤10% of free RAM in RAM. `MIRRORLAB_FRAME_STORE=auto|ram|disk` forces a mode.
  - **Encoding:** branch videos go through `StreamedOutput` / `H264Writer`, which pipe frames into libx264 (OpenCV mp4v is the fallback).
  - **Per-frame work:** use `parallel_frames`/`OrderedPool` (ordered, bounded in-flight). Use `numeric_pool` for band/channel-parallel numerics.
  - **Temporal stats:** use `_temporal_median_banded` / `FrameStore.band`.
  - **Every stage:** wrap it in `with stage(...)` in `execute_job`. Peaks go to the manifest's `resource_usage`.
- **B1 data flow:** B1 returns `(artifacts, kf_dir, rpca_store, out_fps, stab_store)`; B2/B4/B6/B8/B10 consume those stores. Don't reintroduce re-decoding `stabilized_mirror.mp4` (it adds a generation of H.264 loss).
- **B1 RPCA is sketch-and-lift:**
  - IALM runs on a ≤65k-pixel sketch of ≤160 anchor frames.
  - A temporal basis `Q` is lifted to full resolution as `A = Σ F_t Q_tᵀ`, followed by a robust refit.
  - `L_t = A·Q_t` is rendered on demand.
- **B1 alignment:** ORB at ≤1920 px, then ECC sub-pixel refinement (`b1_subpixel`).
- **Analysis resolution:** `analysis_res` param (`native` 1920×1080 default, `1280`, `960`).
- **B4 output cap:** 2560×1440 in both engines.
- **Benchmarking:** synthetic clips with ground truth come from a generator script (see the CHANGELOG measurements). Always run numpy tests with `OPENBLAS_CORETYPE=ARMV8` exported, or the import crashes with SIGILL.
- **GPU/NPU work:** see `GPU_PLAN.md`.
  - **Vulkan B4 post-filter helper:** `gpu/` (build with `gpu/build.sh`; native Termux only). `MIRRORLAB_GPU=auto|on|off`; a startup self-test enables it only if it is faster than the CPU.
  - **Browser B4:** WebGPU with a self-test and JS fallback.
  - **Python B4 is hybrid and deterministic:** the CPU thread pool processes every frame, and frames whose index mod 5 is 0 or 2 go to the GPU (a fixed split, so the output bytes repeat run to run).
- **Browser streaming (more than 60 sampled frames):** `streamMode` in the worker keeps no float32 stacks. `warpedStack`, `rawVideoFrames`, B1's low-rank/sparse stacks and some outputs are `makeLazyFrames` lists: array-like (index, `length`, `map`, `slice`, iteration), cached a few frames deep, recomputed on a miss. Rules: the function behind a lazy list must be pure; a consumer must never write into a frame it was given; read frames in order (a pixel-major loop over a lazy list recomputes every frame for every pixel, which is how B11 was once unusable until it became a histogram); an array method the list lacks falls back to a full copy and bumps `LAZY_STATS.fallbacks`, which a test requires to stay 0. B1 above the anchor limit is `runB1RpcaStreamed` (basis + coefficients, bit-identical to the whole-stack arithmetic). The page's `STREAM_MIN_FRAMES` must equal the worker's `B1_ANCHOR_LIMIT` + 1 (tested). A streamed run posts `output_still` / `output_frames` chunks and a `done` with `streamed: true`; `makeOutputAssembler` restores the old shape. Any change to a branch must keep `tests/js/golden_worker.test.mjs` byte-identical (re-record with `UPDATE_GOLDEN=1` only on purpose) and streamed == whole in `tests/js/stream_pipeline.test.mjs`.
- **Browser worker input:** the page sends only the frames chosen by `pickWorkerFrameIndices`, which must mirror the worker's own sampling. With the ROI mask on, each frame is cropped by `roiCropBox`, whose origin is aligned to 4 px for the stride-4 translation search; changing either breaks bit-parity with the full-frame path.
- **Measuring speed:** wall-clock runs on the phone are unreliable (other apps and thermal throttling swing the same code 5x). Compare old and new code on identical inputs in one session using `time.process_time` minima. The JS test harness runs the page in a `node:vm` context where global lookups such as `Math` are about 10-100x slower than in a browser, so do not time the worker there: evaluate `CV_WORKER_SOURCE` in plain global scope (shim `self`) and use `node --cpu-prof`.
- **Early results:** a Python job publishes each finished branch to `partial_artifacts` (`announce_finished_branches` in `execute_job`: unhashed, `provisional`; the sealed manifest is still the only record) and the page shows them (`showPartialPythonResults`). The browser worker's `postProgress` runs `interimHook`, which posts COPIES of the outputs finished since the last call (`interim_outputs`; later branches still read the originals, so never transfer their buffers early); `showPartialBrowserResults` turns them into provisional artifacts and `publishRunResults` swaps in the final set by artifact id. `populateResultsTab({ keep: true })` is the non-disruptive refresh. A new worker output needs no change here; a new place where a branch starts must call `postProgress`.
- **Overlay compare mode:** `paintCompareFrame(..., { overlay: { blend, alpha } })`; `blend` is a canvas `globalCompositeOperation` from `OVERLAY_BLENDS`.
- Changes are recorded in `CHANGELOG.md`; keep it updated.
- **Run parameters are range-checked** (`PARAM_RANGES` / `PARAM_CHOICES` in `MirrorLab.py`, validated in `RunRequest.validate_params`). A new page control needs an entry there, inside the control's own min/max, or `/api/run` answers 422.
- **B4 is reproducible**: with the GPU on, the device for each frame is a fixed function of its index (`B4_GPU_PERIOD`, `B4_GPU_SLOTS`), never of which worker found the GPU idle. Do not reintroduce a greedy hand-off; the GPU result differs from the CPU one by up to 2/255, so a timing-dependent split changes the output bytes run to run. Check any scheduler change by running one job several times and comparing `video_sha256` values.
- **Jobs outlive the page.** The page remembers the running job (`localStorage` key `mirrorlab_active_job`), polls through connection outages of up to 10 minutes, keeps Cancel visible until the server reports a terminal state, and `GET /api/jobs?active=1` lets a reloaded page find and follow (`resumeServerJobs`, `watchRemoteJob`) or cancel it. With one worker slot an orphaned job blocks every later run.
- **Source integrity** states: `verified`, `unverified` (no record, runs but warns), `MISMATCH` and `RECORD_DAMAGED` (a record exists but cannot be read; both refuse the job). Re-import, ROI re-analysis and window export verify the source too (`verify_source_for_route`; the export re-hashes). The sealed manifest's SHA-256 is returned as `manifest_sha256` and logged so it can be kept outside the evidence folder.
- **Optional seal:** `MIRRORLAB_SEAL_KEY` makes the server write `manifest.hmac` beside each sealed manifest (`write_manifest_seal`; a stale one is removed when no key is set) and bundle it; `verify_bundle.py --key FILE` (bundled inside exported `bundle.zip` archives via `VERIFY_BUNDLE_PY`) verifies it. The key must never be stored in the runs directory.
- A run deletion that fails half-way leaves a `.deleting-*` directory (logged `_FAILED`); `_sweep_deleting_dirs` finishes it at the next start and the quota counts it.
- `runs/` holds real evidence (uploaded source media). Don't delete or rewrite it casually.

<!-- gortex:communities:start -->
## Codebase Overview (generated by Gortex)

- **Languages:** python (primary), , bash, c, contract, css, gitignore, go, html, javascript, js, json, markdown, py, shader, text
- **Entry points:** `MirrorLab.py`, `gpu/b4post.comp`, `gpu/mirrorlab_gpu.c`, `tests/bench.py`
- **Most-referenced symbols:** `$` (611 usages), `numpy` (541 usages), `M` (331 usages), `cv2` (224 usages), `showToast` (123 usages), `append` (113 usages), `get` (93 usages), `match` (93 usages), `addLog` (92 usages), `push` (88 usages)
- **Graph size:** 5805 nodes, 26009 edges
- **Breakdown:** 61 builtins, 23 contracts, 554 docs, 178 files, 1942 functions, 324 imports, 3 macros, 188 methods, 154 modules, 1684 params, 3 strings, 63 types, 628 variables

## MANDATORY: Use Gortex MCP tools instead of Read/Grep/Glob

Gortex is running as an MCP server. You **MUST** prefer graph queries over file reads on every task in this repo — `search_symbols`, `find_usages`, `get_symbol_source`, `get_editing_context`, `smart_context`, `edit_symbol` / `edit_file` / `rename_symbol` / `batch_edit`. Hook posture is configurable; follow every Gortex hook instruction even when `Read` / `Grep` / `Glob` remain callable. The full per-tool catalog loads via `tools/list` — not restated here.

### Calibration: the graph narrows scope, source confirms behavior

The mandate above stands — but graph queries *narrow scope*, they do not *replace reading the implementation*. The graph tells you **where** the logic lives and **what** connects to it; the source tells you **how** it behaves. For the symbol you are about to change or depend on, read its full body with `get_symbol_source` — do not act on a one-line summary alone.

Be especially deliberate with **behavior-critical code** — database migrations, retry / fallback / error-recovery paths, compatibility shims, concurrency-sensitive sections, and the tests that pin them. For these, call `get_symbol_source` and read the real implementation; never pass `compress_bodies:true`, which elides exactly the branches that carry the risk. Reserve compressed bodies and graph summaries for breadth (surveying many symbols); use full source for the few you are about to commit to.

## Required workflow (every task on this repo)

These are not suggestions — run each step at the trigger.

1. Confirm the daemon is up with `index_health` (cheap liveness + scope). Call `graph_stats` only when you actually need node/edge counts or `per_repo` orientation — it returns a large payload and can block during warmup.
2. If `total_nodes` is 0, **call** `index_repository` with `"."` before anything else.
3. In multi-repo mode, **call** `get_active_project` to check scope; use `set_active_project` to switch.
4. Open a non-trivial task with `smart_context` for orientation. For a single known symbol or file, go straight to `search_symbols` / `get_symbol_source` — don't front-load `smart_context` before every read.
5. Before editing a file, **call** `get_editing_context` on it first.
6. Before changing any function signature, **call** `verify_change` to catch broken callers and interface implementors (cross-repo).
7. For any refactor, **call** `get_edit_plan` then `batch_edit` to apply atomically.
8. Verify with the project's real build/test. Reserve `check_guards` for guard-relevant changes and `get_test_targets` to find the tests covering a substantive change — not mechanically after every edit.

<!-- gortex:communities:end -->
