// B1 RPCA in the browser engine: b1_rpca is the pure low-rank frame, b1_display is a separate EXPLORATORY
// enhancement, B7/B9 read the stabilised frames. Python twin: tests/test_b1_rpca.py (same scene and checks).
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

const W = 64, H = 48, N = 12;   // clip size and frame count (the Python twin uses 160x120, 12 frames)
const MARGIN = 6;

// The same smooth scene and moving overlay as the Python test, as RGBA.
function sceneRgb() {
  const out = new Float32Array(W * H * 3);
  const sx = 160 / W, sy = 120 / H;  // keep the pattern's spatial frequency
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const xx = x * sx, yy = y * sy;
    const base = 110 + 40 * Math.sin(xx / 9) * Math.cos(yy / 7) + 0.25 * xx;
    const i = (y * W + x) * 3;
    out[i] = base; out[i + 1] = base * 0.9 + 12 * Math.sin(yy / 5); out[i + 2] = base * 0.8 + 20;
  }
  return out;
}
const SCENE = sceneRgb();
const clamp8 = (v) => Math.max(0, Math.min(255, Math.round(v)));
function overlayBox(i, n) {
  const bs = Math.round(W / 13);
  return [Math.round(i * (W - bs) / Math.max(1, n - 1)), Math.round(H * 0.42), bs];
}
function clip(n, overlay = true) {
  const frames = [];
  for (let i = 0; i < n; i++) {
    const d = new Uint8ClampedArray(W * H * 4);
    for (let p = 0; p < W * H; p++) {
      for (let c = 0; c < 3; c++) d[p * 4 + c] = clamp8(SCENE[p * 3 + c]);
      d[p * 4 + 3] = 255;
    }
    if (overlay) {
      const [x0, y0, bs] = overlayBox(i, n);
      for (let y = y0; y < y0 + bs; y++) for (let x = x0; x < x0 + bs; x++) {
        const o = (y * W + x) * 4; d[o] = d[o + 1] = d[o + 2] = 250;
      }
    }
    frames.push(d);
  }
  return frames;
}

// Drives the worker's onmessage with a full-frame ROI and returns what it posted.
async function runWorker(frames, branches, extraParams = {}) {
  const ctx = loadWorker();
  const posted = [];
  const calls = {};
  ctx.self.postMessage = (m) => posted.push(m);
  ctx.postMessage = ctx.self.postMessage;
  // Record what B7 / B9 are handed (wrap the real functions, same behaviour).
  const realB7 = ctx.runSpectralChromaFrame, realB9 = ctx.runLensGlintDetector;
  vmSet(ctx, 'runSpectralChromaFrame', function (frame, ...rest) { (calls.b7 ||= []).push(frame); return realB7(frame, ...rest); });
  vmSet(ctx, 'runLensGlintDetector', function (frames, ...rest) { calls.b9 = frames; return realB9(frames, ...rest); });
  const quad = [[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]];
  await ctx.self.onmessage({
    data: {
      frames: frames.map((f) => f.slice()), width: W, height: H, q: quad, rectW: W, rectH: H, refInsetMask: null,
      branches, rangeLabel: '[test]', cropOrigin: [0, 0],
      params: { b1_frames: 0, frame_step: 1, sampling_mode: 'step', b1_lambda: 1.0, b1_clahe: 3.2, b4_sharp: 0.55, b3_gamma: 1.0, b5_strength: 0.5, gpu_mode: 'off', b7_mode: 'dstretch', b7_boost: 2.2, b9_sensitivity: 1.3, ...extraParams },
    },
  });
  const done = posted.find((m) => m.type === 'done');
  assert.ok(done, 'worker finished: ' + JSON.stringify(posted.filter((m) => m.type === 'error')));
  return { done, posted, calls, ctx };
}
// The worker functions are plain declarations in the context's global scope; reassigning the global
// property is not enough for function declarations, so evaluate an assignment in the context.
import vm from 'node:vm';
function vmSet(ctx, name, fn) { ctx.__tmp = fn; vm.runInContext(name + ' = __tmp;', ctx); delete ctx.__tmp; }

const byId = (done) => Object.fromEntries(done.outputs.map((o) => [o.id, o]));

test('b1_rpca equals the static scene while a moving overlay is in every frame', async () => {
  const { done } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA']);
  const out = byId(done);
  let worst = 0;
  for (const vf of out.b1_rpca.videoFrames) {
    for (let y = MARGIN; y < H - MARGIN; y++) for (let x = MARGIN; x < W - MARGIN; x++) {
      for (let c = 0; c < 3; c++) {
        worst = Math.max(worst, Math.abs(vf[(y * W + x) * 4 + c] - clamp8(SCENE[(y * W + x) * 3 + c])));
      }
    }
  }
  assert.ok(worst <= 3, 'worst error ' + worst + '/255');
});

test('b1_rpca metrics report iterations, convergence and the residual scale honestly', async () => {
  const { done } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA']);
  const m = byId(done).b1_rpca.metrics;
  assert.ok(Number.isInteger(m.iterations) && m.iterations >= 1 && m.iterations <= m.max_iter);
  assert.equal(typeof m.converged, 'boolean');
  assert.equal(m.converged, m.final_residual < m.tolerance);       // converged only if the tolerance was met
  if (!m.converged) assert.equal(m.iterations, m.max_iter);        // otherwise it hit the iteration cap
  assert.ok(m.residual_scale >= 1);
  const sparse = byId(done).b1_sparse;
  assert.equal(sparse.metrics.residual_scale, m.residual_scale);
  assert.ok(sparse.title.includes('sparse residual (reflections and moving objects)'));
  assert.equal(m.separation_meaningful, true);
  assert.equal(done.warnings.length, 0);
});

test('b1_display is a separate EXPLORATORY output that differs from b1_rpca', async () => {
  const { done } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA']);
  const out = byId(done);
  assert.equal(out.b1_display.tier, 'EXPLORATORY');
  assert.ok(out.b1_display.title.includes('EXPLORATORY'));
  assert.equal(out.b1_rpca.tier, 'FORENSIC');
  let diff = 0;
  const a = out.b1_rpca.still, b = out.b1_display.still;
  for (let i = 0; i < a.length; i++) diff += Math.abs(a[i] - b[i]);
  assert.ok(diff / a.length > 3, 'mean abs difference ' + diff / a.length);
  assert.equal(out.b1_display.metrics.consumed_by, 'no analysis branch');
});

test('fewer than 8 frames warns that separation is not meaningful (log, manifest field, metrics)', async () => {
  const { done, posted } = await runWorker(clip(5), ['B1_HOMOGRAPHY_RPCA']);
  assert.equal(done.warnings.length, 1);
  assert.match(done.warnings[0], /5 frame\(s\).*not meaningful/);
  assert.ok(posted.some((m) => m.type === 'log' && m.level === 'WARN' && /not meaningful/.test(m.message)));
  const m = byId(done).b1_rpca.metrics;
  assert.equal(m.separation_meaningful, false);
  assert.equal(m.warning, done.warnings[0]);
});

test('B7 and B9 receive the stabilised frames; B3, B4, B5 and B6 the low-rank frames; nothing reads b1_display', async () => {
  const { done, calls } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA', 'B7_SPECTRAL_CHROMA', 'B9_LENS_GLINT']);
  const out = byId(done);
  const raw = out.raw_baseline.videoFrames;           // the stabilised frames (what the page shows as the raw rectified clip)
  assert.equal(calls.b9.length, N);
  assert.equal(calls.b7.length, N);
  for (let t = 0; t < N; t++) {
    assert.deepEqual([...calls.b9[t]], [...raw[t]], 'B9 frame ' + t);
    assert.deepEqual([...calls.b7[t]], [...raw[t]], 'B7 frame ' + t);
  }
  // and the rule table itself (the wiring above goes through it)
  const { ctx } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA']);
  const probe = (b) => ctx.b1BranchInput(b, 'STAB', 'LOWRANK');
  for (const b of ['B2_OPTICAL_FLOW', 'B7_SPECTRAL_CHROMA', 'B8_GHOST_DECONV', 'B9_LENS_GLINT', 'B10_TEMPORAL_AMP']) assert.equal(probe(b), 'STAB', b);
  for (const b of ['B3_RETINEXFORMER', 'B4_MULTIFRAME_SR', 'B5_WINDOWSEAT', 'B6_UNCERTAINTY_MAP']) assert.equal(probe(b), 'LOWRANK', b);
  assert.throws(() => probe('b1_display'));
});

test('B4 and B3 read the pure low-rank frames', async () => {
  const { done, ctx } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA', 'B4_MULTIFRAME_SR']);
  const out = byId(done);
  assert.ok(out.b4_sr && out.b1_display && out.b1_rpca);
  // B4 is a deterministic function of its input: recompute it from the b1_rpca frames
  const again = ctx.runB4MultiFrameSRVideoPy(out.b1_rpca.videoFrames, W, H, 0.55);
  assert.equal(again.frames.length, out.b4_sr.videoFrames.length);
  for (let t = 0; t < again.frames.length; t++) {
    assert.deepEqual([...again.frames[t]], [...out.b4_sr.videoFrames[t]]);
  }
});

test('the residual scale uses every value of every channel (no biased sub-sample)', async () => {
  const ctx = loadWorker();
  // 3-channel data, one extreme value on the channel a stride-4 sample over interleaved RGB would skip:
  // it is the single maximum, but only 1 of 30000 values, so the 99th percentile ignores it.
  const frame = new Float32Array(30000);
  for (let i = 0; i < frame.length; i++) frame[i] = (i % 7);
  frame[1] = 200;                       // index 1: not a multiple of 4
  assert.equal(ctx.b1ResidualScale([frame]), 6);   // p99 of integer data 0..6 in quarter-level bins is 6 (bin 24 / 4), not 200
});

test('B11 runs through the worker on the stabilised frames and drops the moving overlay (T6.1)', async () => {
  const { done } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA', 'B11_DARK_ENVELOPE']);
  const o = byId(done).b11_dark_envelope;
  assert.ok(o, 'B11 output present');
  assert.equal(o.branch, 'B11_DARK_ENVELOPE');
  assert.equal(o.metrics.percentile, 10);
  assert.equal(o.metrics.frames, N);
  assert.equal(o.metrics.engine, 'browser');
  assert.match(o.metrics.method, /nearest-rank/);
  assert.ok(o.metrics.mean_level_drop > 0);
  // The overlay (level 250) crosses the middle band; the envelope there must sit near the scene, not at 250.
  const y = Math.round(H * 0.42) + 2;
  let worst = 0;
  for (let x = MARGIN; x < W - MARGIN; x++) worst = Math.max(worst, o.still[(y * W + x) * 4] - clamp8(SCENE[(y * W + x) * 3]));
  assert.ok(worst < 40, 'overlay suppressed, residual ' + worst);
});

test('B2 two-plane mask runs through the worker only when asked (T6.5)', async () => {
  const plain = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW']);
  assert.ok(byId(plain.done).b2_flow);
  assert.equal(byId(plain.done).b2_planes, undefined, 'off by default');
  const { done } = await runWorker(clip(N), ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW'], { b2_planes: true, b2_plane_thresh: 1.5 });
  const o = byId(done).b2_planes;
  assert.ok(o, 'plane output present');
  assert.equal(o.videoFrames.length, N, 'one frame per input frame');
  assert.equal(o.metrics.threshold_px, 1.5);
  assert.equal(o.metrics.pairs, N - 1);
  assert.equal(o.metrics.engine, 'browser');
  assert.match(o.metrics.method_note, /examiner/);
});
