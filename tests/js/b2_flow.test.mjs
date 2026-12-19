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

test('the B2 map peaks along the shear boundary (du/dy), not inside the moving halves', () => {
  const ctx = loadWorker();
  const [f0, f1] = pair();
  const { summaryData } = ctx.computeOpticalFlowDivergence([f0, f1], W, H, 1);
  const peak = ctx.colormapTurbo(0.65);
  const rows = new Set();
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const o = (y * W + x) * 4;
    if (summaryData[o] === peak[0] && summaryData[o + 1] === peak[1] && summaryData[o + 2] === peak[2]) rows.add(y);
  }
  assert.ok(rows.size > 0, 'no maximum found');
  for (const y of rows) assert.ok(Math.abs(y - H / 2) <= 5, `maximum at row ${y}, boundary is row ${H / 2}`);
});
