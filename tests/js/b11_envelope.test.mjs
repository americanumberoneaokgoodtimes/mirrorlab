import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T6.1 (browser): same rule and same fixture as tests/test_b11_envelope.py (EXPECTED_SUM / EXPECTED_HEAD there).
const w = loadWorker();
const W = 5, H = 4, N = 9;
const frames = [];
for (let t = 0; t < N; t++) {
  const f = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) for (let c = 0; c < 3; c++) {
    f[(y * W + x) * 4 + c] = (t * 37 + y * 11 + x * 7 + c * 5 + ((t * x * 13) % 29)) % 256;
    f[(y * W + x) * 4 + 3] = 255;
  }
  frames.push(f);
}

test('nearest rank matches the Python engine, half rounding up', () => {
  assert.deepEqual([2, 10, 30].map((p) => w.b11Rank(9, p)), [0, 1, 2]);
  assert.equal(w.b11Rank(11, 15), 2);
  assert.equal(w.b11Rank(2, 30), 0);
  assert.equal(w.b11Rank(1, 10), 0);
  assert.equal(w.b11Rank(500, 30), 150);
});

test('the P10 envelope of the shared fixture equals the Python engine\'s numbers', () => {
  const env = w.temporalPercentileRgba(frames, W, H, 10);
  let sum = 0; const rgb = [];
  for (let p = 0; p < W * H; p++) for (let c = 0; c < 3; c++) { sum += env[p * 4 + c]; rgb.push(env[p * 4 + c]); }
  assert.equal(sum, 1994);
  assert.deepEqual(rgb.slice(0, 12), [3, 8, 13, 14, 19, 17, 25, 30, 24, 36, 41, 46]);
  for (let p = 0; p < W * H; p++) assert.equal(env[p * 4 + 3], 255);
});

test('it picks the exact element, and a sweeping bar drops out while constant glare stays', () => {
  const Wb = 32, Hb = 8, n = 12;
  const clip = [];
  for (let t = 0; t < n; t++) {
    const f = new Uint8ClampedArray(Wb * Hb * 4);
    for (let p = 0; p < Wb * Hb; p++) { f[p * 4] = f[p * 4 + 1] = f[p * 4 + 2] = 70; f[p * 4 + 3] = 255; }
    for (let y = 0; y < Hb; y++) for (let x = 2 * t; x < 2 * t + 3; x++) for (let c = 0; c < 3; c++) f[(y * Wb + x) * 4 + c] = 250;
    for (let c = 0; c < 3; c++) f[c] = 250; // pixel (0,0) never recovers
    clip.push(f);
  }
  const env = w.temporalPercentileRgba(clip, Wb, Hb, 10);
  assert.equal(env[(3 * Wb + 20) * 4], 70, 'the bar is gone');
  assert.equal(env[0], 250, 'glare present in every frame remains');
});
