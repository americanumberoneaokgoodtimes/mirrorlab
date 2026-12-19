import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T6.8: the parts of the live capture assistant that do not need a camera.
const P = loadPage('LIVE_BAND_MIN', 'LIVE_BAND_MAX', 'LIVE_MIN_SEC', 'LIVE_MAX_WIDTH', 'LIVE_SHIFT_RANGE', 'LIVE_MIN_CONFIDENCE', 'liveCaptureSize', 'estimateShift', 'sweepAdvice', 'sweepSummary', 'planCameraLocks', 'liveFrameBytes');

// A textured scene, sampled with a horizontal/vertical offset: the "camera" sees scene(x - ox, y - oy).
function scene(x, y) { return 128 + 60 * Math.sin(x * 0.21 + Math.sin(y * 0.13) * 2) + 50 * Math.cos(y * 0.17 + x * 0.05) + ((x * 7919 + y * 104729) % 23); }
function frame(w, h, ox, oy) {
  const g = new Uint8Array(w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) g[y * w + x] = Math.max(0, Math.min(255, scene(x - ox, y - oy)));
  return g;
}

test('recorded size is at most 960 wide with even sides, never upscaled', () => {
  assert.deepEqual({ ...P.liveCaptureSize(1920, 1080) }, { w: 960, h: 540 });
  assert.deepEqual({ ...P.liveCaptureSize(1280, 720) }, { w: 960, h: 540 });
  assert.deepEqual({ ...P.liveCaptureSize(640, 480) }, { w: 640, h: 480 });
  assert.deepEqual({ ...P.liveCaptureSize(641, 481) }, { w: 642, h: 482 });
  assert.equal(P.liveFrameBytes(960, 540), 960 * 540 * 4);
});

test('the shift between two frames is found to a fraction of a pixel, in both directions', () => {
  const W = 160, H = 90;
  const prev = frame(W, H, 0, 0);
  for (const [dx, dy] of [[3, 0], [-5, 0], [0, 2], [4, -3], [0, 0]]) {
    const r = P.estimateShift(prev, frame(W, H, dx, dy), W, H);
    assert.ok(Math.abs(r.dx - dx) < 0.35 && Math.abs(r.dy - dy) < 0.35, `want (${dx},${dy}) got (${r.dx.toFixed(2)},${r.dy.toFixed(2)})`);
    assert.ok(r.conf > 0.1, 'confident on texture');
  }
});

test('a motion beyond the search range is flagged at the edge, a blank scene is unmeasurable', () => {
  const W = 160, H = 90;
  const prev = frame(W, H, 0, 0);
  const far = P.estimateShift(prev, frame(W, H, 14, 0), W, H);
  assert.equal(far.atEdge, true);
  const flat = new Uint8Array(W * H).fill(120);
  const blank = P.estimateShift(flat, flat, W, H);
  assert.ok(blank.conf < P.LIVE_MIN_CONFIDENCE);
  assert.equal(P.sweepAdvice(blank, 3).status, 'unmeasurable');
  assert.deepEqual({ ...P.estimateShift(new Uint8Array(100), new Uint8Array(100), 10, 10) }, { dx: 0, dy: 0, conf: 0, atEdge: false });
});

test('advice scales to the recorded size and names the problem', () => {
  const sh = (dx, dy, extra) => ({ dx, dy, conf: 0.5, atEdge: false, ...extra });
  assert.equal(P.sweepAdvice(sh(2, 0), 3).status, 'good');  // 6 px/frame
  assert.equal(P.sweepAdvice(sh(1, 0), 3).status, 'slow');  // 3
  assert.equal(P.sweepAdvice(sh(5, 0), 3).status, 'fast');  // 15
  assert.equal(P.sweepAdvice(sh(1.34, 0), 3).status, 'good');  // 4.02
  assert.equal(P.sweepAdvice(sh(4, 0), 3).status, 'good');  // exactly 12
  assert.equal(P.sweepAdvice(sh(2, 0, { atEdge: true }), 3).status, 'fast');
  const diag = P.sweepAdvice(sh(2, 2), 3);
  assert.equal(diag.lateral, false);
  assert.match(diag.message, /up or down/);
  assert.equal(P.sweepAdvice(sh(-2, 0), 3).dir, -1);
  assert.equal(P.sweepAdvice(sh(2, 0), 3).speed, 6);
});

function samples(n, over = {}) { return Array.from({ length: n }, () => ({ status: 'good', speed: 8, dir: 1, lateral: true, ...over })); }

test('a steady sideways sweep of 4 s is accepted; each defect is named', () => {
  assert.deepEqual({ ...P.sweepSummary(samples(60), 4) }.ok, true);
  const slow = P.sweepSummary(samples(60), 2);
  assert.equal(slow.ok, false); assert.match(slow.problems[0], /at least 3 s/);
  const wrongPace = P.sweepSummary(samples(60, { status: 'fast', speed: 20 }), 4);
  assert.equal(wrongPace.ok, false); assert.match(wrongPace.problems.join(' '), /4–12 px/);
  const mixed = P.sweepSummary([...samples(30), ...samples(30, { dir: -1 })], 4);
  assert.match(mixed.problems.join(' '), /direction changed/);
  const drift = P.sweepSummary(samples(60, { lateral: false }), 4);
  assert.match(drift.problems.join(' '), /drifted vertically/);
  const blind = P.sweepSummary(samples(60, { status: 'unmeasurable', speed: 0, dir: 0 }), 4);
  assert.match(blind.problems.join(' '), /could not be measured/);
  assert.equal(P.sweepSummary([], 4).ok, false);
  const ok = P.sweepSummary(samples(60), 4);
  assert.equal(ok.median_speed_px_per_frame, 8); assert.equal(ok.fraction_in_band, 1); assert.equal(ok.direction_consistency, 1);
});

test('camera locks are requested only where the camera offers manual mode, and the rest is reported', () => {
  const full = P.planCameraLocks(
    { exposureMode: ['continuous', 'manual'], focusMode: ['continuous', 'manual'], whiteBalanceMode: ['continuous', 'manual'] },
    { exposureTime: 120, focusDistance: 0.3, colorTemperature: 4500 },
  );
  assert.deepEqual({ ...full.constraints }, { exposureMode: 'manual', exposureTime: 120, focusMode: 'manual', focusDistance: 0.3, whiteBalanceMode: 'manual', colorTemperature: 4500 });
  assert.deepEqual(Array.from(full.locked), ['exposure', 'focus', 'white balance']);
  assert.deepEqual(Array.from(full.unsupported), []);
  const partial = P.planCameraLocks({ exposureMode: ['continuous'], focusMode: ['manual'] }, { focusDistance: 1 });
  assert.deepEqual({ ...partial.constraints }, { focusMode: 'manual', focusDistance: 1 });
  assert.deepEqual(Array.from(partial.unsupported), ['exposure', 'white balance']);
  const none = P.planCameraLocks(undefined, undefined);
  assert.deepEqual({ ...none.constraints }, {});
  assert.deepEqual(Array.from(none.unsupported), ['exposure', 'focus', 'white balance']);
});
