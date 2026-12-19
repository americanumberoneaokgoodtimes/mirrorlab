import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T3.5 (browser twin of tests/test_b3_retinex.py): luminance Retinex, no colour shift, smoothed percentile envelope.
const W = 64, H = 48, N = 24;

function frameF32(t) {
  const f = new Float32Array(W * H * 3);
  let seed = 12345 + t;
  const rnd = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const p = y * W + x;
      let r = 30, g = 20, b = 14;                       // dim warm wall (RGB)
      if (y >= 28 && y < 40 && x >= 8 && x < 20) { r = 60; g = 30; b = 10; }  // red patch
      const d2 = (x - (8 + t * 2)) ** 2 + (y - 12) ** 2;
      const lamp = 230 * Math.exp(-d2 / (2 * 5 * 5));
      const n = (rnd() - 0.5) * 2.4;
      f[p * 3] = Math.min(255, r + lamp + n); f[p * 3 + 1] = Math.min(255, g + lamp + n); f[p * 3 + 2] = Math.min(255, b + lamp + n);
    }
  }
  return f;
}
const meanOf = (rgba, x0, x1, y0, y1, ch) => {
  let s = 0, c = 0;
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) { s += rgba[(y * W + x) * 4 + ch]; c++; }
  return s / c;
};

test('gaussianApproxBlur is a smooth blur of the right width (no box ringing)', () => {
  const ctx = loadWorker();
  const src = new Float32Array(W * H);
  src[(H >> 1) * W + (W >> 1)] = 1000;
  const out = ctx.gaussianApproxBlur(src, W, H, 6);
  let sum = 0; for (const v of out) sum += v;
  assert.ok(Math.abs(sum - 1000) < 1, 'mass is kept');
  const row = (H >> 1) * W;
  // monotone fall-off from the centre: a single box would be flat then drop
  for (let x = (W >> 1); x < (W >> 1) + 12; x++) assert.ok(out[row + x] >= out[row + x + 1] - 1e-4, 'monotone at ' + x);
});

test('luminance Retinex keeps the chromaticity of a patch and lifts it', () => {
  const ctx = loadWorker();
  const env = { lo: null, hi: null };
  let last;
  for (let t = 0; t < N; t++) last = ctx.runMultiScaleRetinexRgba(frameF32(t), W, H, 1.35, env);
  const src = frameF32(N - 1);
  const patch = (arr, stride, ch) => { let s = 0, c = 0; for (let y = 30; y < 38; y++) for (let x = 10; x < 18; x++) { s += arr[(y * W + x) * stride + ch]; c++; } return s / c; };
  const so = [0, 1, 2].map(c => patch(src, 3, c)), oo = [0, 1, 2].map(c => patch(last, 4, c));
  const sSum = so[0] + so[1] + so[2], oSum = oo[0] + oo[1] + oo[2];
  for (let c = 0; c < 3; c++) assert.ok(Math.abs(so[c] / sSum - oo[c] / oSum) < 0.06, 'channel ' + c);
  assert.ok(oSum > 1.5 * sSum, 'lifted');
});

test('frame-to-frame jitter of an untouched region stays under 2 levels with the envelope', () => {
  const ctx = loadWorker();
  const run = (useEnv) => {
    const env = useEnv ? { lo: null, hi: null } : undefined;
    const v = [];
    for (let t = 0; t < N; t++) v.push(meanOf(ctx.runMultiScaleRetinexRgba(frameF32(t), W, H, 1.35, env), 40, 62, 36, 46, 1));
    let d = 0; for (let i = 1; i < v.length; i++) d += Math.abs(v[i] - v[i - 1]);
    return d / (v.length - 1);
  };
  // (Not asserted against the per-frame normalisation: with a moving lamp that one partly cancels the
  // illumination estimate's own response, so the envelope is not always the smaller of the two.)
  const smooth = run(true);
  assert.ok(smooth < 2.0, 'jitter ' + smooth);
});

test('b3SmoothLimits follows 0.85 / 0.15', () => {
  const ctx = loadWorker();
  const first = ctx.b3SmoothLimits({ lo: null, hi: null }, 1, 3);
  assert.deepEqual([first.lo, first.hi], [1, 3]);
  const next = ctx.b3SmoothLimits({ lo: 1, hi: 3 }, 2, 5);
  assert.ok(Math.abs(next.lo - 1.15) < 1e-9 && Math.abs(next.hi - 3.3) < 1e-9);
});
