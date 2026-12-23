import fs from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T3.4: pyramidal Lucas-Kanade recovers a 6 px shift, and the strain map sees pure du/dy shear.
const W = 96, H = 80;
const tex = (x, y) => 128 + 45 * Math.sin(x / 6.5 + 0.7) * Math.cos(y / 5.5) + 35 * Math.sin((x + 1.3 * y) / 9.0);

// Frame 1 = frame 0 with the top half moved right by 6 px and the bottom half moved left by 6 px.
function pair() {
  const f0 = new Float32Array(W * H * 3), f1 = new Float32Array(W * H * 3);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const i = (y * W + x) * 3, s = y < H / 2 ? 6 : -6;
    const a = tex(x, y), b = tex(x - s, y);
    f0[i] = f0[i + 1] = f0[i + 2] = a;
    f1[i] = f1[i + 1] = f1[i + 2] = b;
  }
  return [f0, f1];
}

test('pyramidal LK recovers +-6 px motion on either side of a horizontal boundary', () => {
  const ctx = loadWorker();
  const [f0, f1] = pair();
  const n = W * H;
  const { u } = ctx.pyramidLucasKanade(ctx.lkLuma(f0, n), ctx.lkLuma(f1, n), W, H, 3);
  const med = (y0, y1) => {
    const v = [];
    for (let y = y0; y < y1; y++) for (let x = 12; x < W - 12; x++) v.push(u[y * W + x]);
    return v.sort((a, b) => a - b)[v.length >> 1];
  };
  assert.ok(Math.abs(med(10, 30) - 6) < 1.5, `top median u = ${med(10, 30)}`);
  assert.ok(Math.abs(med(50, 70) + 6) < 1.5, `bottom median u = ${med(50, 70)}`);
});

test('a single-scale step cannot find 6 px (why the pyramid is needed)', () => {
  const ctx = loadWorker();
  const [f0, f1] = pair();
  const n = W * H;
  const { u } = ctx.pyramidLucasKanade(ctx.lkLuma(f0, n), ctx.lkLuma(f1, n), W, H, 1);
  const v = [];
  for (let y = 10; y < 30; y++) for (let x = 12; x < W - 12; x++) v.push(u[y * W + x]);
  v.sort((a, b) => a - b);
  assert.ok(Math.abs(v[v.length >> 1] - 6) > 1.5);
});

test('the B2 map is strongest along the shear boundary (du/dy), not inside the moving halves', () => {
  const ctx = loadWorker();
  const [f0, f1] = pair();
  const { summaryData } = ctx.computeOpticalFlowDivergence([f0, f1], W, H, 0.09);  // about 10 units of strain = full scale
  const level = new Map();
  for (let k = 0; k <= 1000; k++) { const c = ctx.colormapTurbo(k / 1000); level.set(c[0] * 65536 + c[1] * 256 + c[2], k / 1000); }
  const rowMean = (y0, y1) => {
    let sum = 0, cnt = 0;
    for (let y = y0; y < y1; y++) for (let x = 12; x < W - 12; x++) {
      const o = (y * W + x) * 4, v = level.get(summaryData[o] * 65536 + summaryData[o + 1] * 256 + summaryData[o + 2]);
      if (v !== undefined) { sum += v; cnt++; }
    }
    return sum / cnt;
  };
  const boundary = rowMean(H / 2 - 4, H / 2 + 4), top = rowMean(14, 26), bottom = rowMean(54, 66);
  assert.ok(boundary > 1.4 * top && boundary > 1.4 * bottom, `boundary ${boundary}, top ${top}, bottom ${bottom}`);
});

// Audit R-03: the map is on a fixed scale, so a clip with no motion is dark and says so.
test('a static noisy clip is flagged low contrast and a clear shear is not; the scale does not follow the clip', () => {
  const ctx = loadWorker();
  const [f0, f1] = pair();
  const moving = ctx.computeOpticalFlowDivergence([f0, f1], W, H, 1.8);
  assert.equal(moving.stats.low_signal, false);
  let seed = 5;
  const noisy = () => {
    const f = new Float32Array(W * H * 3);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      const v = tex(x, y) + 4 * (seed / 4294967296 - 0.5);
      const i = (y * W + x) * 3; f[i] = f[i + 1] = f[i + 2] = v;
    }
    return f;
  };
  const still = ctx.computeOpticalFlowDivergence([noisy(), noisy(), noisy()], W, H, 1.8);
  assert.equal(still.stats.low_signal, true);
  assert.ok(still.stats.divergence_p99 < moving.stats.divergence_p99);
  const level = (d) => { let m = 0; for (let i = 0; i < d.length; i += 4) m += d[i] + d[i + 1] + d[i + 2]; return m / (d.length / 4); };
  assert.notEqual(level(still.summaryData), level(moving.summaryData));  // not both stretched to the same range
});

test('the frame-difference reference is the median neighbouring-frame difference, and a single frame has none', () => {
  const ctx = loadWorker();
  const mk = (v) => new Float32Array(12).fill(v);
  assert.equal(ctx.frameDifferenceReference([mk(0), mk(10), mk(20), mk(30)]), 10);
  assert.equal(ctx.frameDifferenceReference([mk(0)]), null);
  // The notes are constants in the worker source; the artifacts must carry them.
  const page = fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');
  assert.match(page, /method_note: B4_METHOD_NOTE/);
  assert.match(page, /method_note: B10_METHOD_NOTE/);
});

// Audit V-02: the browser stabiliser reports when the best shift sits on the edge of its search window.
test('estimateFrameTranslation flags a shift at the search bound and not one inside it', () => {
  const ctx = loadWorker();
  const W2 = 120, H2 = 90;
  const mk = (sx) => {
    const d = new Uint8ClampedArray(W2 * H2 * 4);
    for (let y = 0; y < H2; y++) for (let x = 0; x < W2; x++) {
      const v = 128 + 70 * Math.sin((x + sx) / 5.1) * Math.cos(y / 4.3) + 40 * Math.sin((x + sx + y) / 11);
      const i = (y * W2 + x) * 4; d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255;
    }
    return d;
  };
  const small = ctx.estimateFrameTranslation(mk(0), mk(4), W2, H2, null, 10);
  assert.equal(small.atBound, false);
  assert.equal(Math.abs(small[0]), 4);
  const big = ctx.estimateFrameTranslation(mk(0), mk(25), W2, H2, null, 10);
  assert.equal(big.atBound, true);
});
