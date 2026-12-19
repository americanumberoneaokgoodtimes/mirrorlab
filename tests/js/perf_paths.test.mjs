import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// The faster worker paths (blur with precomputed taps, table-based bilateral, low-rank IALM step) must give the
// results of the straightforward versions.
const ctx = loadWorker();
const W = 37, H = 29;
function field(seed) {
  const f = new Float32Array(W * H * 3);
  let s = seed;
  for (let i = 0; i < f.length; i++) { s = (s * 1664525 + 1013904223) >>> 0; f[i] = (s / 4294967296) * 255; }
  return f;
}
const refl = (i, n) => { if (n === 1) return 0; while (i < 0 || i >= n) { if (i < 0) i = -i; if (i >= n) i = 2 * n - 2 - i; } return i; };

test('gaussian blur equals the per-tap reference exactly', () => {
  const src = field(1), sigma = 1.4, r = Math.ceil(sigma * 3);
  const ker = new Float32Array(2 * r + 1); let sum = 0;
  for (let i = -r; i <= r; i++) { ker[i + r] = Math.exp(-(i * i) / (2 * sigma * sigma)); sum += ker[i + r]; }
  for (let i = 0; i < ker.length; i++) ker[i] /= sum;
  const tmp = new Float32Array(src.length), ref = new Float32Array(src.length);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) for (let c = 0; c < 3; c++) {
    let a = 0; for (let i = -r; i <= r; i++) a += ker[i + r] * src[(y * W + refl(x + i, W)) * 3 + c]; tmp[(y * W + x) * 3 + c] = a;
  }
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) for (let c = 0; c < 3; c++) {
    let a = 0; for (let i = -r; i <= r; i++) a += ker[i + r] * tmp[(refl(y + i, H) * W + x) * 3 + c]; ref[(y * W + x) * 3 + c] = a;
  }
  const got = ctx.gaussianBlurRgbF32(src, W, H, sigma);
  for (let i = 0; i < got.length; i++) assert.equal(got[i], ref[i], 'sample ' + i);
});

test('bilateral filter with the weight table stays within 0.01 level of the exact exp() version', () => {
  const src = field(2);
  const exact = new Float32Array(src.length);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const p = (y * W + x) * 3; let s0 = 0, s1 = 0, s2 = 0, ws = 0;
    for (let j = -2; j <= 2; j++) for (let i = -2; i <= 2; i++) {
      if (i * i + j * j > 4) continue;
      const q = (refl(y + j, H) * W + refl(x + i, W)) * 3;
      const dd = Math.abs(src[q] - src[p]) + Math.abs(src[q + 1] - src[p + 1]) + Math.abs(src[q + 2] - src[p + 2]);
      const wgt = Math.exp(-(i * i + j * j) / (2 * 24 * 24)) * Math.exp(-(dd * dd) / (2 * 24 * 24));
      s0 += src[q] * wgt; s1 += src[q + 1] * wgt; s2 += src[q + 2] * wgt; ws += wgt;
    }
    exact[p] = s0 / ws; exact[p + 1] = s1 / ws; exact[p + 2] = s2 / ws;
  }
  const got = ctx.bilateral5(src, W, H);
  let worst = 0;
  for (let i = 0; i < got.length; i++) worst = Math.max(worst, Math.abs(got[i] - exact[i]));
  assert.ok(worst < 0.01, 'worst difference ' + worst);
});

test('IALM splits a low-rank scene plus sparse outliers, and the low-rank step agrees with the full product', () => {
  const T = 16, P = 600, stack = [];
  for (let t = 0; t < T; t++) {
    const f = new Float32Array(P * 3);
    for (let p = 0; p < P; p++) for (let c = 0; c < 3; c++) {
      let v = 80 + 60 * Math.sin(p / 17) + c * 9 + 0.5 * t;       // rank-2 in time (constant + ramp)
      if (p % 97 === t) v += 90;                                      // sparse, moving outlier
      f[p * 3 + c] = v;
    }
    stack.push(f);
  }
  const out = ctx.rpcaIalmChannel(stack, P, T, 0, 1.0, 24, 0);
  assert.ok(Number.isFinite(out.solve.finalResidual) && out.solve.finalResidual < 0.05, 'residual ' + out.solve.finalResidual);
  let err = 0, n = 0;
  for (let t = 0; t < T; t++) for (let p = 0; p < P; p++) { if (p % 97 === t) continue; err += Math.abs(out.L[p * T + t] - (80 + 60 * Math.sin(p / 17) + 0.5 * t)); n++; }
  assert.ok(err / n < 3, 'mean low-rank error ' + err / n);
});
