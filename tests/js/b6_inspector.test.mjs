import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker, loadPage } from './harness.mjs';

// T5.3 (browser): similarity numbers in the worker, the plot helpers and the jump-to-frame behaviour.
const w = loadWorker();
const rgba = (n, f) => { const d = new Uint8ClampedArray(n * 4); for (let i = 0; i < n; i++) { const v = f(i); d[i * 4] = d[i * 4 + 1] = d[i * 4 + 2] = v; d[i * 4 + 3] = 255; } return d; };

test('identical frames: SSIM 1, PSNR 100 dB, edge recall 1', () => {
  const W = 32, H = 32;
  const a = rgba(W * H, (i) => ((i % W) < 16 ? 40 : 200));
  const r = w.computeUncertaintyMapRgba(a, W, H, a, W, H);
  assert.equal(r.ssim, 1);
  assert.equal(r.psnrDb, 100);
  assert.equal(r.edgeRecall, 1);
});

test('a smoothed or noisy candidate scores lower on every measure, and the unverified ratio is unchanged in kind', () => {
  const W = 48, H = 48;
  const ref = rgba(W * H, (i) => (((i % W) >> 3) + (((i / W) | 0) >> 3)) % 2 ? 220 : 30);
  const flat = rgba(W * H, () => 125);
  const r = w.computeUncertaintyMapRgba(ref, W, H, flat, W, H);
  assert.ok(r.ssim < 0.8 && r.ssim > 0, 'ssim ' + r.ssim);  // uniform blocks: only the luminance term differs
  assert.ok(r.psnrDb > 0 && r.psnrDb < 12);
  assert.ok(r.edgeRecall < 0.2);
  assert.ok(Number.isFinite(r.unverifiedRatio));
});

test('block SSIM and PSNR match a straightforward reference computation', () => {
  const W = 24, H = 16;
  const a = rgba(W * H, (i) => (i * 7) % 256), b = rgba(W * H, (i) => (i * 11 + 5) % 256);
  const got = w.blockSsimPsnr(a, b, W, H);
  // reference: per 8x8 block, population variance, same constants
  const g = (d, p) => Math.round(0.299 * d[p * 4] + 0.587 * d[p * 4 + 1] + 0.114 * d[p * 4 + 2]);
  let total = 0, count = 0, se = 0;
  for (let p = 0; p < W * H; p++) se += (g(a, p) - g(b, p)) ** 2;
  for (let by = 0; by < H / 8; by++) for (let bx = 0; bx < W / 8; bx++) {
    const xs = [], ys = [];
    for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) { const p = (by * 8 + y) * W + bx * 8 + x; xs.push(g(a, p)); ys.push(g(b, p)); }
    const mean = (v) => v.reduce((s, t) => s + t, 0) / v.length;
    const mx = mean(xs), my = mean(ys);
    const vx = mean(xs.map((t) => (t - mx) ** 2)), vy = mean(ys.map((t) => (t - my) ** 2));
    const cxy = mean(xs.map((t, i) => (t - mx) * (ys[i] - my)));
    const c1 = (0.01 * 255) ** 2, c2 = (0.03 * 255) ** 2;
    total += ((2 * mx * my + c1) * (2 * cxy + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2)); count++;
  }
  assert.ok(Math.abs(got.ssim - total / count) < 1e-9);
  assert.ok(Math.abs(got.psnr - 10 * Math.log10(65025 / (se / (W * H)))) < 1e-9);
});

const P = loadPage('B6_SERIES', 'b6Extreme', 'b6PlotPoints', 'b6FrameFromX');

test('worst and best frame depend on which way is good for the series', () => {
  const v = [0.9, 0.5, 0.7, 0.95];
  assert.equal(P.b6Extreme(v, true, true), 1);
  assert.equal(P.b6Extreme(v, true, false), 3);
  assert.equal(P.b6Extreme(v, false, true), 3, 'for unverified edges higher is worse');
  assert.equal(P.b6Extreme(v, false, false), 1);
  assert.equal(P.b6Extreme([NaN, NaN], true, true), null);
  assert.equal(P.b6Extreme([NaN, 0.3, 0.3], true, true), 1, 'first on ties, missing values skipped');
});

test('plot points span the width, put higher values higher up, and handle flat or missing data', () => {
  const pts = P.b6PlotPoints([0, 1, 0.5], 100, 50, 0);
  assert.deepEqual([...pts.map((p) => p[0])], [0, 50, 100]);
  assert.equal(pts[1][1], 0);
  assert.equal(pts[0][1], 50);
  assert.equal(P.b6PlotPoints([2, 2, 2], 100, 50, 0)[0][1], 25);
  assert.equal(P.b6PlotPoints([1, NaN], 100, 50, 0)[1][1], null);
  assert.equal(P.b6PlotPoints([3], 100, 50, 0)[0][0], 50);
});

test('clicking x maps back to the nearest frame, clamped', () => {
  assert.equal(P.b6FrameFromX(0, 106, 11), 0);
  assert.equal(P.b6FrameFromX(6 + 50, 106, 11), 5);
  assert.equal(P.b6FrameFromX(500, 106, 11), 10);
  assert.equal(P.b6FrameFromX(-9, 106, 11), 0);
  assert.equal(P.b6FrameFromX(10, 106, 1), 0);
});

test('jump selects B6 on the right, stops playback and shows that frame', () => {
  const ctx = loadPage('findB6Artifact', 'jumpToB6Frame');
  const els = {};
  ctx.$ = (id) => (els[id] ??= { value: '', textContent: '', classList: { toggle() {} } });
  ctx.state = { artifacts: [{ id: 'raw_baseline' }, { id: 'b6_uncertainty', metrics: { per_frame: { ssim: [1, 2, 3] } } }], compareRightIdx: 0, resFrameIdx: 0, resIsPlaying: true };
  const calls = [];
  ctx.getMaxComparatorFrames = () => 3; ctx.renderCompareWipe = () => calls.push('wipe'); ctx.refreshCompareFrames = () => calls.push('refresh'); ctx.renderB6Inspector = () => calls.push('plot');
  ctx.jumpToB6Frame(2);
  assert.equal(ctx.state.compareRightIdx, 1);
  assert.equal(ctx.state.resFrameIdx, 2);
  assert.equal(ctx.state.resIsPlaying, false);
  assert.equal(els['compare-right-select'].value, '1');
  assert.deepEqual(calls, ['wipe', 'refresh', 'plot']);
  ctx.jumpToB6Frame(99);
  assert.equal(ctx.state.resFrameIdx, 2, 'clamped to the last frame');
  ctx.jumpToB6Frame(null);
  assert.equal(ctx.state.resFrameIdx, 2);
});
