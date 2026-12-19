import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T6.3: ruler statistics, 1-D profile sampling, rise distance and the "Send Δ to B8" rules.
const P = loadPage('RULER_MAX_SAMPLES', 'RULER_STEP_PX', 'RULER_SOFT_PX', 'RULER_NO_B8', 'rulerStats', 'rulerSampleCount', 'sampleProfile', 'riseDistance', 'compareToNative', 'rulerB8Offset', 'B8_SLIDER_LIMIT');

test('Δx, Δy and Euclidean length', () => {
  const s = P.rulerStats([10, 20], [13, 24]);
  assert.deepEqual({ ...s }, { dx: 3, dy: 4, len: 5 });
  assert.deepEqual({ ...P.rulerStats([5, 5], [2, 1]) }, { dx: -3, dy: -4, len: 5 });
});

test('one sample per pixel step, between 2 and 512', () => {
  assert.equal(P.rulerSampleCount(0), 2);
  assert.equal(P.rulerSampleCount(10), 11);
  assert.equal(P.rulerSampleCount(10.2), 12);
  assert.equal(P.rulerSampleCount(5000), 512);
});

test('profile values are real pixel values along the line, in order', () => {
  // image: pixel (x, y) = (x*10, y*10, 5)
  const get = (x, y) => [Math.max(0, x) * 10, Math.max(0, y) * 10, 5];
  const pr = P.sampleProfile(get, [0, 0], [4, 0], 5);
  assert.deepEqual(Array.from(pr.r), [0, 10, 20, 30, 40]);
  assert.deepEqual(Array.from(pr.g), [0, 0, 0, 0, 0]);
  assert.deepEqual(Array.from(pr.b), [5, 5, 5, 5, 5]);
  const diag = P.sampleProfile(get, [0, 0], [3, 3], 4);
  assert.deepEqual(Array.from(diag.r), [0, 10, 20, 30]);
  assert.deepEqual(Array.from(diag.g), [0, 10, 20, 30]);
  assert.equal(P.sampleProfile(get, [0, 0], [4, 0], 5).luma[1].toFixed(3), (0.299 * 10 + 0.587 * 0 + 0.114 * 5).toFixed(3));
});

test('a hard step has a rise of about a pixel; a vignette ramp takes most of the line', () => {
  const step = Array.from({ length: 41 }, (_, i) => (i < 20 ? 40 : 200));
  const a = P.riseDistance(step, 40);
  assert.equal(a.kind, 'sharp step edge');
  assert.ok(a.rise_px <= 1.5, String(a.rise_px));
  assert.equal(a.range, 160);
  const ramp = Array.from({ length: 41 }, (_, i) => 40 + 4 * i);
  const b = P.riseDistance(ramp, 40);
  assert.equal(b.kind, 'gradual (vignette-like)');
  assert.ok(b.rise_px > 25, String(b.rise_px));
  const soft = Array.from({ length: 41 }, (_, i) => (i < 15 ? 40 : i > 25 ? 200 : 40 + (i - 15) * 16));
  const sf = P.riseDistance(soft, 40);
  assert.equal(sf.kind, 'soft edge');
  assert.ok(sf.rise_px > 3 && sf.rise_px <= 12, String(sf.rise_px));
  assert.equal(P.riseDistance(Array.from({ length: 41 }, (_, i) => (i < 20 ? 40 : 200)).reverse(), 40).kind, 'sharp step edge', 'a falling edge is measured the same way');
});

test('flat or tiny profiles report no edge', () => {
  assert.equal(P.riseDistance([100, 101, 99, 100, 102], 4), null);
  assert.equal(P.riseDistance([100], 0), null);
});

test('comparator canvas points map into the stream, minus the banner strip', () => {
  const off = { width: 200, height: 120 };  // 20 px banner + 100 px body
  // canvas: 200 wide, 130 tall with a 30 px shared banner; the stream has a 20 px banner of its own
  const [x, y] = P.compareToNative(off, 20, 200, 130, 30, 100, 80);
  assert.equal(x, 100);
  assert.equal(y, 50, '(80 - 30) / 100 of the 100 px body');
});

test('Send Δ to B8 rules: rectified, non-zero, clamped; never from the stage or a 2x output', () => {
  const m = (dx, dy, extra) => ({ stats: { dx, dy, len: Math.hypot(dx, dy) }, src: { id: 'b1_rpca', b8: true, ...extra } });
  assert.deepEqual({ ...P.rulerB8Offset(m(12.4, -7.6)) }, { ok: true, dx: 12, dy: -8, clamped: false });
  assert.deepEqual({ ...P.rulerB8Offset(m(90, 0)) }, { ok: true, dx: 48, dy: 0, clamped: true });
  assert.equal(P.rulerB8Offset(m(0.2, -0.3)).ok, false, 'rounds to zero');
  const stage = P.rulerB8Offset(m(10, 10, { id: 'stage', b8: false }));
  assert.equal(stage.ok, false); assert.match(stage.why, /not rectified/);
  const sr = P.rulerB8Offset(m(10, 10, { id: 'b4_sr', b8: false }));
  assert.equal(sr.ok, false); assert.match(sr.why, /analysis size/);
  assert.ok(P.RULER_NO_B8.has('b4_sr'));
});
