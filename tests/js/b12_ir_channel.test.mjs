import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T6.2 (browser): same formulas and the same fixture as tests/test_b12_ir_channel.py.
const w = loadWorker();
const W = 5, H = 4, N = 6;
const frames = [];
for (let t = 0; t < N; t++) {
  const f = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) for (let c = 0; c < 3; c++) {
    f[(y * W + x) * 4 + c] = (t * 41 + y * 17 + x * 9 + c * 23 + ((t * y * 7) % 31) + (((x + 1) * (y + 2) * (c + 1) * 37) % 53)) % 256;
    f[(y * W + x) * 4 + 3] = 255;
  }
  frames.push(f);
}
const first10 = (img) => Array.from({ length: 10 }, (_, p) => img[p * 4]);

test('magenta excess, Cr and Cb of the shared fixture equal the Python engine', () => {
  assert.deepEqual(first10(w.runIrChannelFrame(frames[2], W, H, 'ir_magenta', 3).frame), [49, 128, 128, 208, 128, 128, 128, 128, 49, 49]);
  assert.deepEqual(first10(w.runIrChannelFrame(frames[2], W, H, 'cr', 3).frame), [64, 107, 70, 113, 90, 79, 70, 62, 66, 57]);
  assert.deepEqual(first10(w.runIrChannelFrame(frames[2], W, H, 'cb', 3).frame), [137, 152, 194, 210, 172, 184, 194, 204, 135, 145]);
});

test('the flicker heat-map of the shared fixture equals the Python engine', () => {
  const fm = w.runIrFlickerMap(frames, W, H, 3);
  let sum = 0;
  for (let p = 0; p < W * H; p++) { sum += fm.frame[p * 4] + fm.frame[p * 4 + 1] + fm.frame[p * 4 + 2]; assert.equal(fm.frame[p * 4 + 3], 255); }
  assert.equal(sum, 11475);
});

test('hand-computed pixels: excess, planes, clipping, neutral chroma', () => {
  const px = (r, g, b) => Uint8ClampedArray.from([r, g, b, 255]);
  assert.equal(w.runIrChannelFrame(px(200, 100, 200), 1, 1, 'ir_magenta', 1).frame[0], 228);
  assert.equal(w.runIrChannelFrame(px(0, 255, 0), 1, 1, 'ir_magenta', 1).frame[0], 0);
  assert.equal(w.runIrChannelFrame(px(0, 0, 255), 1, 1, 'ir_magenta', 1).frame[0], 255);
  assert.deepEqual(['r', 'g', 'b'].map((v) => w.runIrChannelFrame(px(30, 20, 10), 1, 1, v, 1).frame[0]), [30, 20, 10]);
  assert.equal(w.runIrChannelFrame(px(255, 255, 255), 1, 1, 'cr', 1).frame[0], 128);
  assert.equal(w.runIrChannelFrame(px(255, 255, 255), 1, 1, 'cb', 1).frame[0], 128);
  assert.ok(w.runIrChannelFrame(px(255, 0, 0), 1, 1, 'cr', 1).frame[0] > 250);
  const r = w.runIrChannelFrame(Uint8ClampedArray.from([200, 100, 200, 255, 0, 255, 0, 255]), 2, 1, 'ir_magenta', 1);
  assert.equal(r.meanE, (100 - 255) / 2);
});

test('a pulsing patch lights the flicker map, a constant one does not', () => {
  const Wp = 24, Hp = 16, n = 10;
  const clip = [];
  for (let t = 0; t < n; t++) {
    const f = new Uint8ClampedArray(Wp * Hp * 4);
    for (let p = 0; p < Wp * Hp; p++) { f[p * 4] = f[p * 4 + 1] = f[p * 4 + 2] = 95; f[p * 4 + 3] = 255; }
    for (let y = 4; y < 10; y++) for (let x = 4; x < 10; x++) if (t % 2 === 0) { const i = (y * Wp + x) * 4; f[i] = 230; f[i + 2] = 230; }
    for (let y = 12; y < 16; y++) for (let x = 16; x < 24; x++) { const i = (y * Wp + x) * 4; f[i] = 230; f[i + 2] = 230; }
    clip.push(f);
  }
  const fm = w.runIrFlickerMap(clip, Wp, Hp, 3);
  assert.ok(fm.frame[(6 * Wp + 6) * 4] > 200, 'pulse');
  assert.equal(fm.frame[(13 * Wp + 18) * 4], 0, 'constant patch');
  assert.ok(fm.maxStd > 50);
  assert.ok(fm.means[0] > fm.means[1]);
});
