import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T3.1 (browser twin of tests/test_b1_anchor.py): choosing the stabilisation anchor.
const page = () => loadPage('B1_BEZEL_RING_PX', 'B1_ANCHOR_MIN_TEXTURE', 'resolveB1Anchor', 'anchorTexture');
const QUAD = [[90, 70], [230, 70], [230, 170], [90, 170]];

test('auto picks the bezel ring only when the glass is clear of the frame border', () => {
  const ctx = page();
  assert.equal(ctx.resolveB1Anchor(undefined, QUAD, 320, 240), 'bezel_ring');
  assert.equal(ctx.resolveB1Anchor('auto', [[0, 0], [319, 0], [319, 239], [0, 239]], 320, 240), 'interior');
  assert.equal(ctx.resolveB1Anchor('exterior', QUAD, 320, 240), 'exterior');
  assert.equal(ctx.resolveB1Anchor('interior', QUAD, 320, 240), 'interior');
  assert.equal(ctx.resolveB1Anchor('nonsense', QUAD, 320, 240), 'bezel_ring');
});

test('the same decision as the Python engine on the same geometry', () => {
  const ctx = page();
  // 18 px margin is the limit (2 * 28 / 3 = 18): 17 px is "touching", 18 px is clear
  assert.equal(ctx.resolveB1Anchor('auto', [[17, 40], [100, 40], [100, 100], [17, 100]], 320, 240), 'interior');
  assert.equal(ctx.resolveB1Anchor('auto', [[18, 40], [100, 40], [100, 100], [18, 100]], 320, 240), 'bezel_ring');
});

test('a flat or noisy surround has too little structure; a textured one has enough', () => {
  const ctx = page();
  const w = 64, h = 64, mask = new Uint8Array(w * h).fill(1);
  const flat = new Uint8ClampedArray(w * h * 4).fill(60);
  assert.ok(ctx.anchorTexture(flat, w, h, mask) < ctx.B1_ANCHOR_MIN_TEXTURE);
  const stripes = new Uint8ClampedArray(w * h * 4);
  for (let p = 0; p < w * h; p++) { const v = ((p % w) >> 2) % 2 ? 200 : 40; stripes.fill(v, p * 4, p * 4 + 4); }
  assert.ok(ctx.anchorTexture(stripes, w, h, mask) > ctx.B1_ANCHOR_MIN_TEXTURE);
  assert.equal(ctx.anchorTexture(stripes, w, h, new Uint8Array(w * h)), 0);
});
