import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T4.6: B8 packs R and G into one complex FFT. Filtering is linear and W is the transform of a real kernel, so each
// channel must come out as if it had been transformed on its own.
const W = 48, H = 36;
function image(seed) {
  const d = new Uint8ClampedArray(W * H * 4);
  let s = seed;
  const rnd = () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
  for (let i = 0; i < W * H; i++) {
    const x = i % W, y = (i / W) | 0;
    d[i * 4] = 40 + 120 * Math.abs(Math.sin(x / 5)) + rnd() * 20;
    d[i * 4 + 1] = 200 * ((x >> 3) + (y >> 3) & 1) + rnd() * 10;
    d[i * 4 + 2] = (x * 5 + y * 3) % 256;
    d[i * 4 + 3] = 255;
  }
  return d;
}
function only(src, ch) {
  const d = new Uint8ClampedArray(src.length);
  for (let i = 0; i < W * H; i++) { d[i * 4 + ch] = src[i * 4 + ch]; d[i * 4 + 3] = 255; }
  return d;
}

test('packed channels equal channels transformed alone (to the rounding of a level)', () => {
  const ctx = loadWorker();
  const img = image(5);
  const full = ctx.deconvolveGhostWienerPy(img, W, H, 7, -4, 0.3);
  for (let ch = 0; ch < 3; ch++) {
    const alone = ctx.deconvolveGhostWienerPy(only(img, ch), W, H, 7, -4, 0.3);
    let worst = 0;
    for (let i = 0; i < W * H; i++) worst = Math.max(worst, Math.abs(full[i * 4 + ch] - alone[i * 4 + ch]));
    assert.ok(worst <= 1, 'channel ' + ch + ' differs by ' + worst);
  }
  assert.equal(full[3], 255);
});

test('four FFT passes per frame instead of six, with the same output as one pair per channel', () => {
  const ctx = loadWorker();
  const img = image(3);
  let calls = 0;
  const real = ctx.fft2d;
  ctx.fft2d = (...a) => { calls++; return real(...a); };
  const packed = ctx.deconvolveGhostWienerPy(img, W, H, 7, -4, 0.3);
  assert.equal(calls, 4);
  // reference: the previous implementation, one forward + one inverse transform per channel (6 passes)
  const pad = Math.max(24, 14, 8);
  const pw = ctx.nextPow2(W + 2 * pad), ph = ctx.nextPow2(H + 2 * pad);
  const { Wr, Wi } = ctx.ghostWienerFilter(pw, ph, 7, -4, 0.3);
  const re = new Float64Array(pw * ph), im = new Float64Array(pw * ph);
  let worst = 0, refCalls = 0;
  ctx.fft2d = (...a) => { refCalls++; return real(...a); };
  for (let c = 0; c < 3; c++) {
    im.fill(0);
    for (let y = 0; y < ph; y++) { const sy = ctx.reflect101(y - pad, H); for (let x = 0; x < pw; x++) re[y * pw + x] = img[(sy * W + ctx.reflect101(x - pad, W)) * 4 + c]; }
    ctx.fft2d(re, im, pw, ph, false);
    for (let i = 0; i < pw * ph; i++) { const a = re[i], b = im[i]; re[i] = a * Wr[i] - b * Wi[i]; im[i] = a * Wi[i] + b * Wr[i]; }
    ctx.fft2d(re, im, pw, ph, true);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) worst = Math.max(worst, Math.abs(Math.max(0, Math.min(255, Math.round(re[(y + pad) * pw + x + pad]))) - packed[(y * W + x) * 4 + c]));
  }
  assert.equal(refCalls, 6);
  assert.ok(worst <= 1, 'worst difference ' + worst);
});

test('the Wiener filter is computed once for a run of frames with the same offset', () => {
  const ctx = loadWorker();
  const a = ctx.ghostWienerFilter(64, 64, 3, 2, 0.3);
  assert.equal(ctx.ghostWienerFilter(64, 64, 3, 2, 0.3), a);
  assert.notEqual(ctx.ghostWienerFilter(64, 64, 3, 2, 0.31), a);
});
