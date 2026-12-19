# Browser Streaming Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the browser engine process clips far longer than today's RAM gate allows (target: 5000 frames at the default rectified size) by streaming frames through the per-frame branches instead of holding every stack in memory, with outputs byte-identical to the current engine.

**Architecture:** The worker today builds `warpedStack` (Float32, 12 B/px/frame), then `lowRankStack`, `sparseStack`, a stabilised stack and one RGBA frame array per branch, all for the whole clip. Above 60 frames B1 already works from 60 anchor frames and a rank-k basis `U`, then fits every frame independently, so that path can be re-ordered into "build basis once, then loop over frames and hand each frame to the consumers". Per-frame and short-window branches consume that loop. Whole-clip branches keep a frame cap and are refused by name above it. Output frames move into a sink so the page can hold them compressed.

**Tech Stack:** Vanilla JS in `index.html` (`CV_WORKER_SOURCE` template literal plus page code), Node test runner (`tests/js/`), `tests/test_css_classes.py`.

**Spec:** none written. The requirement is the user's question "why can't we process videos in batches instead of refusing for RAM?" and the analysis in the chat (Python engine already streams; the wall is the browser worker). Decisions taken here that the user has not confirmed are marked **[DECISION]**.

## Reality check (written after Tasks 1-5 were implemented and measured)

- The "5000 frames in a browser tab" target in the Goal is **not reachable by streaming the worker alone**. Measured at 320x192, B1+B7+B3+B10, 90 frames: 285 MB -> 140 MB above the source frames. The float32 stacks (about 48% of the old per-frame cost) are gone and B1's remaining cost is a fixed solver peak that does not grow with the clip. What still grows per frame: the imported 8-bit source frames (about 2 MB each at 960 px, needed to recompute the warp), and the outputs of branches that cannot be lazy (B3's running envelope, B10's moving averages, B2's accumulator), about 0.25 MB per frame per output. Thousands of frames need those two stored losslessly compressed or on disk (OPFS); that is a separate piece of work and is listed as not done.
- Whole-clip branches (B9, B11, B12 flicker) need no refusal after all: with lazy frame lists they read frames in order, and B11 became a histogram. Task 6's hard caps are replaced by an honest estimate (`STREAM_MIN_FRAMES`, `maxBrowserFramesWithin`).
- Task 3 became a streamed B1 that stores only the basis and per-frame coefficients; Tasks 2 and 5 became the lazy frame lists instead of a hand-written pipeline per branch; Task 4 became chunked outputs (`output_still` / `output_frames`) plus a page-side assembler with a pluggable store.

## Global Constraints

- Outputs must be byte-identical to the current engine for the same input: every output frame of every branch, every still (so every artifact SHA-256), every `metrics` value. A task that cannot meet this stops and reports.
- `CV_WORKER_SOURCE` is a template literal: no backticks (not even in comments), no `${`, no backslashes (including `\'`).
- B4 and B8 stay within 3/255 of the Python engine; the Python engine is not changed by this plan.
- Never feed `b1_display` into an analytical branch; keep EXPLORATORY banners; SHA-256 provenance semantics unchanged (stills are hashed PNG bytes).
- New Tailwind classes must already exist in the inlined CSS (`tests/test_css_classes.py`); use inline style otherwise.
- `.gitignore` line 1 is `*/`: new test files and the golden file need `git add -f`.
- Do not time the worker inside the `node:vm` harness (global lookups are 10-100x slower than a browser); measure in plain global scope with `node --cpu-prof`.
- Update `CHANGELOG.md` and `CLAUDE.md` gotchas in the last task; nothing is committed without being asked.

## Review Focus

- A clip of exactly 60, 61 and 62 frames (the boundary between full-matrix IALM and the anchor path): outputs identical to today at each.
- A clip whose frame count is not a multiple of anything (T=61, step 3, autofit) and a clip of 1-2 frames: no off-by-one in windows (B2 pairs, B4 median window, B10 EMA).
- Cancel pressed mid-stream: the worker stops, the page keeps the previous results, no half-written artifact is published.
- A branch selection that mixes streamable and whole-clip branches above the cap: the refusal names the whole-clip branches and offers the fix; nothing runs.
- Memory actually falls: peak `performance.memory` (or the harness's heap) for 600 frames must be at most 1/3 of the current engine, otherwise the task did not deliver.

---

### Task 1: Golden baseline of today's worker outputs

**Files:**
- Create: `tests/js/helpers/worker_plain.mjs`, `tests/js/golden_worker.test.mjs`, `tests/js/golden/worker_outputs.json`

**Interfaces:**
- Produces: `runWorkerPlain({frames, width, height, branches, params}) -> Promise<{done, posted}>` which evaluates `CV_WORKER_SOURCE` in plain global scope (shim `self.postMessage`), and `hashOutputs(done) -> Record<outputId, {still: sha256hex, frames: sha256hex}>`.

- [ ] **Step 1:** Write `runWorkerPlain` and `hashOutputs` (SHA-256 via `node:crypto` over the concatenated bytes of `still` and of `videoFrames`).
- [ ] **Step 2:** Write `golden_worker.test.mjs`: a deterministic 240x160 clip generator `makeClip(n)` (moving bright block over a textured scene) and tests for n = 12, 60, 61, 90 frames with the full branch list except B3 and B5. Each asserts `hashOutputs(done)` deep-equals the entry in `golden/worker_outputs.json`; with env `UPDATE_GOLDEN=1` it writes the file instead.
- [ ] **Step 3:** Run `UPDATE_GOLDEN=1 node --test tests/js/golden_worker.test.mjs` on the unmodified worker, then run without the env var. Expected: PASS, and the JSON holds one entry per (n, output id).
- [ ] **Step 4:** `git add -f` the three files. This file is the safety net for every later task; do not regenerate it after Task 1.

### Task 2: Lazy warped source

**Files:**
- Modify: `index.html` (worker: the loop that fills `warpedStack`, and its consumers `runB1Rpca`, `computeOpticalFlowDivergence`, `runTemporalMicroAmplifier`, the `rawVideoFrames` map)
- Test: `tests/js/golden_worker.test.mjs` (unchanged), `tests/js/warped_source.test.mjs`

**Interfaces:**
- Produces: `makeWarpedSource(frames: Uint8ClampedArray[], pickedIndices: number[], shifts: [number, number][], H, width, height, rectW, rectH) -> { length: number, get(t: number): Float32Array, pixCount: number }`. `get` is a pure function of its arguments (recomputes `warpFrameToFloat32`); an LRU of 4 frames avoids repeated work in sequential passes.

- [ ] **Step 1:** Write `warped_source.test.mjs`: for the 12-frame clip, `makeWarpedSource(...).get(t)` equals `warpFrameToFloat32(...)` for every t (`assert.deepEqual` on the typed arrays), and `get(t)` twice returns equal contents.
- [ ] **Step 2:** Run it; expect FAIL (`makeWarpedSource` undefined).
- [ ] **Step 3:** Implement `makeWarpedSource`; compute `shifts` in one pass over `estimateFrameTranslation` (keeps the existing per-frame progress messages).
- [ ] **Step 4:** Where T <= 60, or any selected branch still needs the whole stack, materialise `warpedStack = Array.from({length}, (_, t) => src.get(t))` so nothing downstream changes yet. Run the golden tests: all PASS.

### Task 3: Streaming B1 above 60 frames

**Files:**
- Modify: `index.html` (worker: `rpcaChannelAdaptive`, `runB1Rpca`)
- Test: `tests/js/golden_worker.test.mjs` (n = 61, 90), `tests/js/b1_stream.test.mjs`

**Interfaces:**
- Consumes: `WarpedSource` from Task 2.
- Produces: `b1AnchorBasis(src: WarpedSource, lmbdaScale: number, maxIter: number) -> { U: Float32Array[3], rankK: number[3], anchorSolve: object[3] }` (IALM on the 60 anchors per channel, then the spectrum-based rank and `U`, exactly the code now inside `rpcaChannelAdaptive`), and `b1FitFrame(basis, f: Float32Array, pixCount: number) -> { low: Float32Array, sparse: Float32Array }` (the per-frame Huber coefficient fit and soft threshold now inside the `for t` loop; `low` and `sparse` are RGB-interleaved like `warpedStack` frames).

- [ ] **Step 1:** Write `b1_stream.test.mjs`: for the 90-frame clip, collecting `b1FitFrame(b1AnchorBasis(src, 1.0, 24), src.get(t), pixCount)` over all t equals the `lowRankStack` and `sparseStack` the current `runB1Rpca` returns (`deepEqual` per frame). Compute the reference by calling today's `runB1Rpca` on the materialised stack in the same test.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Extract the two functions from `rpcaChannelAdaptive` without changing arithmetic order; make `rpcaChannelAdaptive` call them so the golden tests keep passing for the old path.
- [ ] **Step 4:** Run `b1_stream` and golden n = 61, 90. Expected: PASS. If an output differs by one ulp, fix the extraction; do not loosen the assertion.

### Task 4: Frame sinks for outputs

**Files:**
- Modify: `index.html` (worker output assembly; page `runSelectedBranches` artifact loop and `registerArtifact`)
- Test: `tests/js/frame_sink.test.mjs`, golden tests

**Interfaces:**
- Produces: worker side `makeFrameSink(w: number, h: number, mode: 'array' | 'png') -> { push(rgba: Uint8ClampedArray): void, finish(): Promise<{ frames?: Uint8ClampedArray[], blobs?: Blob[] }> }`. `'array'` reproduces today's `videoFrames`. `'png'` **[DECISION]** stores lossless PNG blobs via `OffscreenCanvas.convertToBlob` (about 3-5x smaller than RGBA, no quality change); the page decodes them lazily through the existing `ensureArtifactFrames` / `MAX_DECODED_VIDEOS` mechanism.

- [ ] **Step 1:** Write `frame_sink.test.mjs`: `'array'` sink returns the pushed frames unchanged; the `'png'` sink is exercised with a stub `OffscreenCanvas` (record `convertToBlob` calls, assert one per pushed frame in order).
- [ ] **Step 2:** Run; expect FAIL. Implement the sink; route every existing `videoFrames` producer in the worker through an `'array'` sink. Golden tests must still PASS.
- [ ] **Step 3:** Page: when the worker returns `blobs`, `registerArtifact` stores them as the artifact's lazy frame source. Add a page test with a stubbed decoder that `ensureArtifactFrames` returns RGBA equal to the originals.

### Task 5: Per-frame and windowed branches over the stream

**Files:**
- Modify: `index.html` (worker: B7 `runSpectralChromaFrame`, B8, B12 `runIrChannelFrame`, B6, B2 `computeOpticalFlowDivergence`, B4 `runB4MultiFrameSRVideoPy`, B10 `runTemporalMicroAmplifier`)
- Test: golden tests, `tests/js/stream_branches.test.mjs`

**Interfaces:**
- Consumes: `makeWarpedSource`, `b1AnchorBasis`, `b1FitFrame`, `makeFrameSink`.
- Produces: `const STREAMABLE_BRANCHES: Set<string>` = B1, B2, B4, B6, B7, B8, B10, B12 views other than `flicker`; `runStreamed(ctx) -> Promise<outputs>` which runs one pass over t = 0..T-1 and feeds each selected consumer. Windows: B2 keeps the previous frame; B4 keeps a ring of 5 low-rank frames and gets `fusedBg` from a pre-pass over the 45 evenly spaced frames it already uses; B10 keeps its EMA state and gets the clip mean from a pre-pass that sums `src.get(t)` in order.

- [ ] **Step 1:** Write `stream_branches.test.mjs`: for T = 61 and 90, `runStreamed` outputs equal the golden hashes per branch, and for T = 1 and 2 (B2 and B4 windows degenerate) they equal the materialised path.
- [ ] **Step 2:** Run; expect FAIL. Implement one consumer at a time, re-running after each (B7, B8, B12 views, B6, then B2, B4, B10). The arithmetic and iteration order inside each consumer must not change.
- [ ] **Step 3:** Run golden + stream tests; all PASS. Add the memory check: with a 600-frame 240x160 clip run both paths under `node --expose-gc` and assert `process.memoryUsage().heapUsed + arrayBuffers` high-water mark of the streamed path is under one third of the materialised path (sampled between stages).

### Task 6: Whole-clip branches and the gate

**Files:**
- Modify: `index.html` (page: `estimateBrowserBytes`, `evaluateRamGate`, run gate in `runSelectedBranches`)
- Test: `tests/js/ram_gate_stream.test.mjs`

**Interfaces:**
- Produces: `const WHOLE_CLIP_BRANCHES = {B9_LENS_GLINT: 600, B11_DARK_ENVELOPE: 600, B12_IR_CHANNEL_ISO: 600 /* flicker view only */, B3_RETINEXFORMER: 600, B5_WINDOWSEAT: 600}` (**[DECISION]** caps; B9 and B11 need whole-clip statistics, B3/B5 read low-rank frames, to be confirmed in Step 1), and `planBrowserRun(nFrames, w, h, branches, params) -> { mode: 'whole' | 'stream', refusal: string | null, wholeClipBlockers: string[] }`.
- `estimateBrowserBytes` gains the streamed model: per-frame cost drops to the sink bytes only; `mode: 'stream'` is chosen when T > 60 and every selected branch is in `STREAMABLE_BRANCHES` or under its cap.

- [ ] **Step 1:** Read B3's and B5's use of the low-rank stack and fix their entries in `WHOLE_CLIP_BRANCHES` (write the finding in the test as a comment).
- [ ] **Step 2:** Write `ram_gate_stream.test.mjs`: 5000 frames with B1+B7+B8 gives `mode: 'stream'` and no refusal; 5000 frames with B1+B9 gives a refusal that names `B9_LENS_GLINT`, its cap, and the suggestion "deselect it or trim to 600 frames"; 50 frames keeps `mode: 'whole'`.
- [ ] **Step 3:** Run; expect FAIL. Implement `planBrowserRun`, call it from the import gate and the run gate, and pass `mode` to the worker so Task 5's `runStreamed` is used only in stream mode.
- [ ] **Step 4:** Run the full JS and Python suites. Expected: all PASS, golden unchanged.

### Task 7: Cancellation, progress, docs

**Files:**
- Modify: `index.html` (worker loop checks the cancel flag every frame; progress labels), `CHANGELOG.md`, `CLAUDE.md`
- Test: `tests/js/stream_cancel.test.mjs`

- [ ] **Step 1:** Write `stream_cancel.test.mjs`: after the first N frames a `cancel` message makes the worker post `error` containing `Cancelled`, and no `done`; the page-side `state.artifacts` is untouched (reuse the `browserRun` fixture from `run_attribution.test.mjs`).
- [ ] **Step 2:** Run; expect FAIL. Implement the per-frame cancel check in `runStreamed` and its pre-passes.
- [ ] **Step 3:** CHANGELOG entry (what streams, what is refused and why, the lossless PNG sink), `CLAUDE.md` gotcha on `STREAMABLE_BRANCHES` / `WHOLE_CLIP_BRANCHES` and "a new branch must be added to one of them".
- [ ] **Step 4:** Manual check in a real browser (cannot be automated here): load a 600-frame clip, run B1+B7+B8, confirm the tab stays under the browser's task manager figure for the old engine divided by three, scrub the comparator, export a PNG. Record the numbers in the CHANGELOG entry.

---

## Self-review

- **Coverage:** streaming B1, per-frame consumers, output memory, the gate, cancellation, docs. The Python engine is unchanged by design.
- **Open decisions for the user:** lossless PNG blobs for stored playback frames; the 600-frame caps for whole-clip branches; whether `B12 flicker` should become a streaming statistic later (not in this plan: YAGNI, and its float order would differ).
- **Risk:** Task 5 touches seven branches in one file; the golden hashes from Task 1 are the guard. Task 3 is exact only if the extraction keeps summation order.
