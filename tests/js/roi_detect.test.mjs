import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T3.9 (browser side): the Auto-Detect Mirror heuristic finds a dark, low-contrast bezel.
const page = () => loadPage('detectMirrorQuadBrowser');
const W = 320, H = 240, TRUTH = [60, 40, 260, 200];

function scene({ wall = 14, bezel = 30, glass = 9, noise = 1.0, withMirror = true } = {}) {
  const d = new Uint8ClampedArray(W * H * 4);
  let seed = 99;
  const rnd = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296 - 0.5; };
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let v = wall;
    if (withMirror && x >= TRUTH[0] && x < TRUTH[2] && y >= TRUTH[1] && y < TRUTH[3]) {
      v = (x < TRUTH[0] + 6 || x >= TRUTH[2] - 6 || y < TRUTH[1] + 6 || y >= TRUTH[3] - 6) ? bezel : glass;
    }
    v += rnd() * 2 * noise;
    const i = (y * W + x) * 4;
    d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255;
  }
  return d;
}
const iou = (q) => {
  const [l, t, r, b] = [q[0][0], q[0][1], q[2][0], q[2][1]];
  const ix = Math.max(0, Math.min(r, TRUTH[2]) - Math.max(l, TRUTH[0])), iy = Math.max(0, Math.min(b, TRUTH[3]) - Math.max(t, TRUTH[1]));
  const inter = ix * iy, uni = (r - l) * (b - t) + (TRUTH[2] - TRUTH[0]) * (TRUTH[3] - TRUTH[1]) - inter;
  return inter / uni;
};

test('finds a dark low-contrast bezel', () => {
  const ctx = page();
  const res = ctx.detectMirrorQuadBrowser(scene(), W, H);
  assert.ok(res, 'found');
  assert.ok(iou(res.quad) > 0.9, 'IoU ' + iou(res.quad) + ' ' + JSON.stringify(res.quad));
});

test('finds a bright mirror too', () => {
  const ctx = page();
  const res = ctx.detectMirrorQuadBrowser(scene({ wall: 90, bezel: 200, glass: 60 }), W, H);
  assert.ok(res && iou(res.quad) > 0.9);
});

test('a frame with no mirror gives null, not a made-up quad', () => {
  const ctx = page();
  assert.equal(ctx.detectMirrorQuadBrowser(scene({ withMirror: false }), W, H), null);
});
