// G-17 / plan task 19: the browser's pre-analysis motion label must not call a still scene a pan.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

test('browserMotionProfile: still, noisy-still, pan, parallax, and nothing measured', () => {
  const { browserMotionProfile } = loadPage('MOTION_STILL_LEVEL', 'MOTION_PARALLAX_LEVEL', 'browserMotionProfile');
  assert.equal(browserMotionProfile({ hasRange: true, measured: 500, meanAbsDiff: 0 }), 'STATIC', 'identical first and last frames');
  assert.equal(browserMotionProfile({ hasRange: true, measured: 500, meanAbsDiff: 1.2 }), 'STATIC', 'sensor noise only');
  assert.equal(browserMotionProfile({ hasRange: true, measured: 500, meanAbsDiff: 5 }), 'ROTATIONAL_PAN');
  assert.equal(browserMotionProfile({ hasRange: true, measured: 500, meanAbsDiff: 20 }), 'LATERAL_PARALLAX');
  assert.equal(browserMotionProfile({ hasRange: false, measured: 500, meanAbsDiff: 0 }), 'STATIC', 'a one-frame trim');
  assert.equal(browserMotionProfile({ hasRange: true, measured: 0, meanAbsDiff: 0 }), 'UNKNOWN', 'an empty ROI measures nothing');
});

test('blockinessRatio: about 1 for noise, large for 8x8 blocks, null with no grid or no mask', () => {
  const { blockinessRatio } = loadPage('blockinessRatio');
  const w = 64, h = 48;
  let seed = 7; const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  const noise = new Float32Array(w * h).map(() => 128 + (rnd() - 0.5) * 60);
  const blocky = new Float32Array(w * h);
  for (let by = 0; by < h; by += 8) for (let bx = 0; bx < w; bx += 8) {
    let m = 0; for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) m += noise[(by + y) * w + bx + x]; m /= 64;
    for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) { const p = (by + y) * w + bx + x; blocky[p] = m + (noise[p] - m) / 60; }
  }
  const all = new Uint8Array(w * h).fill(1);
  assert.ok(Math.abs(blockinessRatio(noise, w, h, all) - 1) < 0.15);
  assert.ok(blockinessRatio(blocky, w, h, all) > 3);
  assert.equal(blockinessRatio(new Float32Array(w * h).fill(9), w, h, all), 1);
  assert.equal(blockinessRatio(noise, 8, 8, null), null);
  assert.equal(blockinessRatio(noise, w, h, new Uint8Array(w * h)), null);
});
