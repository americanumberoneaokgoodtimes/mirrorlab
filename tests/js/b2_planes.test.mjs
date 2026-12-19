import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T6.5 (browser): same algorithm as tests/test_b2_planes.py.
const w = loadWorker();
const W = 320, H = 240;

function lcg(seed) { let a = seed >>> 0; return () => { a = (Math.imul(a, 1664525) + 1013904223) >>> 0; return a / 4294967296; }; }
function gauss(r) { return Math.sqrt(-2 * Math.log(r() + 1e-12)) * Math.cos(2 * Math.PI * r()); }
function twoPlaneFlow(noise = 0.05) {
  const r = lcg(3);
  const u = new Float32Array(W * H), v = new Float32Array(W * H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const left = x < 0.55 * W;
    u[y * W + x] = (left ? 0.1 : 4.0 + 0.01 * (x - 200)) + noise * gauss(r);
    v[y * W + x] = (left ? -0.05 : 1.5 + 0.004 * (y - 120)) + noise * gauss(r);
  }
  return { u, v };
}

test('the sampler gives the same numbers as the Python engine', () => {
  const r = w.mulberry32(12345);
  assert.deepEqual([r(), r(), r()].map((x) => Number(x.toFixed(9))), [0.979728268, 0.306752264, 0.484205422]);
});

test('a homography is recovered exactly from four points', () => {
  const H0 = [1.02, 0.01, 3.0, -0.01, 0.99, -2.0, 1e-5, 2e-5, 1.0];
  const P = [[10, 20], [300, 30], [290, 200], [15, 210]];
  const px = P.map((p) => p[0]), py = P.map((p) => p[1]);
  const Q = P.map((p) => w.planeApply(H0, p[0], p[1]));
  const H = w.planeHFromPoints(px, py, Q.map((q) => q[0]), Q.map((q) => q[1]), [0, 1, 2, 3]);
  for (const q of [[100, 100], [50, 180]]) {
    const a = w.planeApply(H0, q[0], q[1]), b = w.planeApply(H, q[0], q[1]);
    assert.ok(Math.abs(a[0] - b[0]) < 1e-6 && Math.abs(a[1] - b[1]) < 1e-6);
  }
});

test('two planes are found and each side is assigned to its own plane', () => {
  const { u, v } = twoPlaneFlow();
  const seg = w.segmentPlanes(u, v, W, H, 1.0, 1001);
  assert.equal(seg.two_planes, true);
  assert.ok(seg.separation_px > 2);
  assert.ok(seg.frac1 + seg.frac2 > 0.9, String(seg.frac1 + seg.frac2));
  let leftA = 0, leftN = 0, rightB = 0, rightN = 0, leftB = 0;
  const l1 = (() => { let a = 0, b = 0; for (let j = 0; j < seg.gh; j++) for (let i = 0; i < seg.gw; i++) { const k = j * seg.gw + i; if (seg.xs[i] < 0.55 * W - 4) { a += seg.p1[k] > 0.5; } else { b += seg.p1[k] > 0.5; } } return a > b; })();
  const left = l1 ? seg.p1 : seg.p2, right = l1 ? seg.p2 : seg.p1;
  for (let j = 0; j < seg.gh; j++) for (let i = 0; i < seg.gw; i++) {
    const k = j * seg.gw + i;
    if (seg.xs[i] < 0.55 * W - 4) { leftN++; leftA += left[k] > 0.5; leftB += right[k] > 0.5; }
    else if (seg.xs[i] > 0.55 * W + 4) { rightN++; rightB += right[k] > 0.5; }
  }
  assert.ok(leftA / leftN > 0.95, 'left covered ' + leftA / leftN);
  assert.ok(rightB / rightN > 0.95, 'right covered ' + rightB / rightN);
  assert.ok(leftB / leftN < 0.05, 'right plane leaks into the left ' + leftB / leftN);
});

test('one plane stays one plane; garbage flow yields no confident plane; tiny frames do not crash', () => {
  const r = lcg(1);
  const u = new Float32Array(W * H), v = new Float32Array(W * H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { u[y * W + x] = 2 + 0.004 * x + 0.05 * gauss(r); v[y * W + x] = -1 + 0.002 * y + 0.05 * gauss(r); }
  const one = w.segmentPlanes(u, v, W, H, 1.0, 5);
  assert.equal(one.two_planes, false);
  assert.ok(one.frac1 > 0.95);
  assert.equal(Math.max(...one.p2), 0);
  const g = lcg(9);
  const gu = new Float32Array(W * H).map(() => 8 * gauss(g)), gv = new Float32Array(W * H).map(() => 8 * gauss(g));
  const junk = w.segmentPlanes(gu, gv, W, H, 1.0, 7);
  assert.equal(junk.two_planes, false);
  assert.ok(junk.frac1 < 0.3);
  const tiny = w.segmentPlanes(new Float32Array(81), new Float32Array(81), 9, 9, 1.0, 1);
  assert.equal(tiny.points, 0);
  const fr = w.planeFrameRgba(tiny, 9, 9);
  assert.equal(fr.length, 9 * 9 * 4);
  assert.equal(Math.max(...Array.from(fr).filter((_, i) => i % 4 !== 3)), 0);
});

test('frame colours: blue = plane 1, red = plane 2, no green', () => {
  const { u, v } = twoPlaneFlow(0.02);
  const seg = w.segmentPlanes(u, v, W, H, 1.0, 11);
  const fr = w.planeFrameRgba(seg, W, H);
  let maxR = 0, maxG = 0, maxB = 0;
  for (let p = 0; p < W * H; p++) { maxR = Math.max(maxR, fr[p * 4]); maxG = Math.max(maxG, fr[p * 4 + 1]); maxB = Math.max(maxB, fr[p * 4 + 2]); assert.equal(fr[p * 4 + 3], 255); }
  assert.ok(maxR > 200 && maxB > 200);
  assert.equal(maxG, 0);
});
