import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const plain = (v) => JSON.parse(JSON.stringify(v));
const range = (n) => Array.from({ length: n }, (_, i) => i);

test('summarizeImport: a missing frame is reported', () => {
  const { summarizeImport } = loadPage('summarizeImport');
  const planned = range(10);
  const r = plain(summarizeImport(planned, planned.filter((i) => i !== 4)));
  assert.equal(r.complete, false);
  assert.deepEqual(r.missing, [4]);
  assert.match(r.reason, /1 of 10 planned frames were not captured/);
});

test('summarizeImport: fully captured is complete; causes are carried into the reason', () => {
  const { summarizeImport } = loadPage('summarizeImport');
  const ok = plain(summarizeImport(range(10), range(10)));
  assert.deepEqual(ok, { complete: true, missing: [], reason: '' });
  const bad = plain(summarizeImport(range(3), [0], ['stalled']));
  assert.match(bad.reason, /2 of 3.*stalled/);
  assert.equal(plain(summarizeImport(range(3), range(3), ['x'], { forceIncomplete: true })).complete, false);
});

// A fake <video>: seeking works unless the time is in `stuck`, in which case 'seeked' never fires.
function makePage({ fps = 10, duration = 2, stuck = () => false, stallAll = false } = {}) {
  const ctx = loadPage('seekVideoExact', 'summarizeImport', 'selectFrameIndices', 'decodeHtml5VideoFramesRange');
  const seeks = [];
  ctx.state = {};
  ctx.URL = { createObjectURL: () => 'blob:x', revokeObjectURL() {} };
  ctx.setTimeout = (fn, ms) => setTimeout(fn, Math.min(ms, 5));
  ctx.document = {
    createElement(tag) {
      if (tag === 'canvas') {
        return { getContext: () => ({
          drawImage(v) { this.last = v.currentTime; },
          getImageData() { return { width: 4, height: 4, tag: 'img' }; },
        }) };
      }
      const L = {};
      const v = {
        duration, videoWidth: 16, videoHeight: 16, readyState: 4, _t: 0,
        set src(_) { setTimeout(() => v.onloadeddata && v.onloadeddata(), 0); },
        get currentTime() { return v._t; },
        set currentTime(t) {
          seeks.push(t);
          if (stallAll || stuck(t)) return;
          v._t = t;
          setTimeout(() => (L.seeked || []).slice().forEach((f) => f()), 0);
        },
        addEventListener(n, f) { (L[n] ||= []).push(f); },
        removeEventListener(n, f) { L[n] = (L[n] || []).filter((x) => x !== f); },
      };
      return v;
    },
  };
  return { ctx, seeks };
}

test('decode: every planned frame is captured by seeking, including the first', async () => {
  const { ctx, seeks } = makePage();
  const r = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 });
  assert.equal(r.frames.length, 11);
  assert.deepEqual(plain(r.captured), range(11));
  assert.equal(r.summary.complete, true);
  assert.equal(r.frameTimes[0], 0);
  assert.equal(r.gridFpsOrigin, 'container');
  assert.ok(seeks.length >= 10);
});

test('decode: a frame whose seek never completes is counted missing, not dropped silently', async () => {
  const { ctx } = makePage({ stuck: (t) => Math.abs(t - 0.4) < 1e-6 });
  const r = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 });
  assert.equal(r.frames.length, 10);
  assert.equal(r.summary.complete, false);
  assert.deepEqual(plain(r.summary.missing), [4]);
  assert.match(r.summary.reason, /1 seeks did not complete/);
});

test('decode: a stall never resolves as success', async () => {
  const { ctx } = makePage({ stallAll: true });
  const r = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 });
  assert.equal(r.frames.length, 1); // frame 0 is already showing, so it needs no seek
  assert.equal(r.summary.complete, false);
  assert.equal(r.summary.missing.length, 10);
  assert.match(r.summary.reason, /consecutive failed seeks/);
});

test('decode: frames beyond the budget cap are counted missing with the reason', async () => {
  const { ctx } = makePage();
  const r = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 5, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 });
  assert.equal(r.frames.length, 5);
  assert.equal(r.summary.complete, false);
  assert.deepEqual(plain(r.summary.missing), [5, 6, 7, 8, 9, 10]);
  assert.match(r.summary.reason, /6 frames beyond the frame-budget cap of 5/);
});

test('decode: step sampling is kept (no silent spread); autofit only when chosen', async () => {
  const { ctx } = makePage();
  const step = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, frameStep: 2, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 });
  assert.deepEqual(plain(step.captured), [0, 2, 4, 6, 8, 10]);
  assert.equal(step.samplingMode, 'step');
  const auto = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 4, samplingMode: 'autofit', gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 });
  assert.equal(auto.samplingMode, 'autofit');
  assert.equal(auto.frames.length, 4);
  assert.equal(auto.summary.complete, true);
  assert.ok(auto.notes.some((n) => /autofit/.test(n)));
});

test('decode: an unread framerate is reported as an assumed grid', async () => {
  const { ctx } = makePage();
  const r = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, startSec: 0, endSec: 1 });
  assert.equal(r.gridFpsOrigin, 'assumed_default');
  assert.ok(r.notes.some((n) => /not read from the file/.test(n)));
});

test('decode: cancellation (source changed) aborts the import', async () => {
  const { ctx } = makePage();
  await assert.rejects(ctx.decodeHtml5VideoFramesRange({}, { isCancelled: () => true, gridFps: 10 }), /cancelled/);
});

test('buildSourceDecode uses the backend key names and caps the listed indices', () => {
  const { buildSourceDecode, summarizeImport } = loadPage('buildSourceDecode', 'summarizeImport');
  const s = summarizeImport(range(12000), []);
  const b = plain(buildSourceDecode(12000, s, ['n']));
  assert.equal(b.planned_count, 12000);
  assert.equal(b.missing_indices.length, 10000);
  assert.equal(b.missing_count, 12000);
  assert.equal(b.decode_complete, false);
  assert.match(b.decode_warning, /^Decode incomplete:/);
});
