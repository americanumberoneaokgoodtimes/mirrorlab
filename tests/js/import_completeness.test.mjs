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
  assert.deepEqual(plain(summarizeImport(range(10), range(10))), { complete: true, missing: [], reason: '' });
  assert.match(plain(summarizeImport(range(3), [0], ['stalled'])).reason, /2 of 3.*stalled/);
  assert.equal(plain(summarizeImport(range(3), range(3), ['x'], { forceIncomplete: true })).complete, false);
});

test('summarizeImport: duplicate planned indices count once; an empty plan is not complete', () => {
  const { summarizeImport } = loadPage('summarizeImport');
  const r = plain(summarizeImport([0, 1, 1, 2, 2], [0, 1]));
  assert.deepEqual(r.missing, [2]);
  assert.match(r.reason, /1 of 3 planned/);
  assert.deepEqual(plain(summarizeImport([], [])), { complete: false, missing: [], reason: 'empty plan' });
});

// A fake <video> that models what browsers do. Setting currentTime reports the target at once while
// `seeking` stays true; the shown frame (floor(t * fps)) only changes, and 'seeked' only fires,
// when the seek completes. `stuck(t, n)` (n = how many seeks to t were requested so far) makes a
// seek never complete, leaving the previous frame on screen.
function makePage({ fps = 10, duration = 2, stuck = () => false, rvfc = false, mediaOffset = () => 0, frameOf = (n) => n } = {}) {
  const ctx = loadPage('seekOnce', 'seekVideoExact', 'summarizeImport', 'describeBudgetTruncation',
    'gridFrameCount', 'selectFrameIndices', 'decodeHtml5VideoFramesRange');
  const seeks = [];
  const count = new Map();
  ctx.state = {};
  ctx.URL = { createObjectURL: () => 'blob:x', revokeObjectURL() {} };
  ctx.setTimeout = (fn, ms) => setTimeout(fn, Math.min(ms, 8));
  ctx.document = {
    createElement(tag) {
      if (tag === 'canvas') {
        return { getContext: () => ({
          video: null,
          drawImage(v) { this.video = v; },
          getImageData() { return { width: 4, height: 4, data: new Uint8ClampedArray([frameOf(this.video._shown)]) }; },
        }) };
      }
      const L = {};
      const v = {
        duration, videoWidth: 16, videoHeight: 16, readyState: 4, seeking: false, _t: 0, _shown: 0,
        set src(_) { setTimeout(() => v.onloadeddata && v.onloadeddata(), 0); },
        get currentTime() { return v._t; },
        set currentTime(t) {
          seeks.push(t);
          const n = (count.get(t.toFixed(4)) || 0) + 1;
          count.set(t.toFixed(4), n);
          v._t = t;
          v.seeking = true;
          if (stuck(t, n)) return;
          setTimeout(() => {
            v._shown = Math.floor(t * fps + 1e-9);
            v.seeking = false;
            (L.seeked || []).slice().forEach((f) => f());
          }, 0);
        },
        addEventListener(n, f) { (L[n] ||= []).push(f); },
        removeEventListener(n, f) { L[n] = (L[n] || []).filter((x) => x !== f); },
      };
      if (rvfc) {
        v.requestVideoFrameCallback = (cb) => setTimeout(() => cb(0, { mediaTime: v._shown / fps + mediaOffset(v._shown) }), 0);
      }
      return v;
    },
  };
  return { ctx, seeks };
}

const O = { maxFrames: 100, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1 };
const shownFrames = (r) => [...r.frames.map((f) => f.data[0])];

test('decode: every planned frame is captured and the frame shown equals the planned frame', async () => {
  const { ctx } = makePage({ rvfc: true });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.deepEqual(plain(r.captured), range(11));
  assert.deepEqual(shownFrames(r), range(11));
  assert.equal(r.summary.complete, true);
  assert.equal(r.frameIdentityVerified, true);
  assert.equal(r.timesPresented, true);
  assert.equal(r.frameTimes[3], 0.3);
});

test('decode: seeks target the middle of the frame interval, never the exact frame start', async () => {
  const { ctx, seeks } = makePage();
  await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.ok(Math.abs(seeks[0] - 0.05) < 1e-9);
  assert.ok(seeks.every((t) => Math.abs(t * 10 - Math.round(t * 10)) > 0.4));
});

test('seekVideoExact: a pending seek (currentTime already at the target) is not success', async () => {
  const { ctx } = makePage();
  const v = ctx.document.createElement('video');
  v.currentTime = 0.5;      // never completes: no timer, we override below
  v.seeking = true;
  const r = await ctx.seekVideoExact({ ...v, seeking: true, readyState: 4, currentTime: 0.5, duration: 2,
    addEventListener() {}, removeEventListener() {} }, 0.5, 20);
  assert.equal(r.ok, false);
});

test('decode: the retry after a timed-out seek does not accept the stale frame', async () => {
  // The first seek to t=0.45 never completes. The browser now reports currentTime 0.45 with the
  // previous frame (3) still shown; a retry that trusted currentTime would store frame 3 as frame 4.
  const { ctx } = makePage({ stuck: (t, n) => Math.abs(t - 0.45) < 1e-9 && n === 1 });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.deepEqual(plain(r.captured), range(11));
  assert.deepEqual(shownFrames(r), range(11));
  assert.equal(r.summary.complete, true);
});

test('decode: a frame whose seek never completes is counted missing', async () => {
  const { ctx } = makePage({ stuck: (t) => Math.abs(t - 0.45) < 1e-9 });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.equal(r.frames.length, 10);
  assert.deepEqual(plain(r.summary.missing), [4]);
  assert.equal(r.summary.complete, false);
  assert.match(r.summary.reason, /1 seeks did not complete/);
});

test('decode: a stall never resolves as success', async () => {
  const { ctx } = makePage({ stuck: () => true });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.equal(r.frames.length, 0);
  assert.equal(r.summary.complete, false);
  assert.equal(r.summary.missing.length, 11);
  assert.match(r.summary.reason, /consecutive failed seeks/);
});

test('decode: frames excluded only by the budget are reported apart, not as loss', async () => {
  const { ctx } = makePage();
  const r = await ctx.decodeHtml5VideoFramesRange({}, { ...O, maxFrames: 5 });
  assert.equal(r.frames.length, 5);
  assert.equal(r.summary.complete, true);
  assert.deepEqual(plain(r.summary.missing), []);
  const t = plain(r.truncated);
  assert.equal(t.count, 6);
  assert.equal(t.first_index, 5);
  assert.equal(t.last_index, 10);
  assert.match(t.note, /^Frames 6-11 of the selected range were not imported \(frame budget 5\)\.$/);
});

test('decode: a presented frame time a frame away from the plan is rejected and counted', async () => {
  const { ctx } = makePage({ rvfc: true, mediaOffset: (n) => (n === 3 ? -0.1 : 0) });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.deepEqual(plain(r.summary.missing), [3]);
  assert.equal(r.summary.complete, false);
  assert.match(r.summary.reason, /presented frame time differed/);
});

test('decode: without requestVideoFrameCallback frame identity is reported as not verified', async () => {
  const { ctx } = makePage({ rvfc: false });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.equal(r.summary.complete, true);
  assert.equal(r.frameIdentityVerified, false);
  assert.equal(r.timesPresented, false);
  assert.match(r.frameIdentityReason, /requestVideoFrameCallback is unavailable/);
  assert.ok(r.notes.some((n) => /Frame identity not verified/.test(n)));
});

test('decode: an assumed or measured grid fps is flagged as unverified identity', async () => {
  for (const origin of ['assumed_default', 'measured']) {
    const { ctx } = makePage({ rvfc: true });
    const r = await ctx.decodeHtml5VideoFramesRange({}, { ...O, gridFpsOrigin: origin });
    assert.equal(r.frameIdentityVerified, false, origin);
    assert.match(r.frameIdentityReason, /not an exact container rate/);
  }
  const { ctx } = makePage({ rvfc: true });
  const none = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, startSec: 0, endSec: 1 });
  assert.equal(none.gridFpsOrigin, 'assumed_default');
});

test('decode: byte-identical consecutive frames are flagged as suspected duplicates', async () => {
  const { ctx } = makePage({ rvfc: true, frameOf: () => 7 });
  const r = await ctx.decodeHtml5VideoFramesRange({}, O);
  assert.equal(r.suspectedDuplicates, 10);
  assert.equal(r.frameIdentityVerified, false);
  assert.match(r.summary.reason + r.notes.join(' '), /suspected duplicate/);
});

test('decode: step sampling is kept (no silent spread); autofit only when chosen', async () => {
  const { ctx } = makePage();
  const step = await ctx.decodeHtml5VideoFramesRange({}, { ...O, frameStep: 2 });
  assert.deepEqual(plain(step.captured), [0, 2, 4, 6, 8, 10]);
  assert.equal(step.samplingMode, 'step');
  const auto = await ctx.decodeHtml5VideoFramesRange({}, { ...O, maxFrames: 4, samplingMode: 'autofit' });
  assert.equal(auto.samplingMode, 'autofit');
  assert.equal(auto.frames.length, 4);
  assert.equal(auto.truncated, null);
  assert.ok(auto.notes.some((n) => /autofit/.test(n)));
});

test('decode: cancellation (source changed) aborts the import', async () => {
  const { ctx } = makePage();
  await assert.rejects(ctx.decodeHtml5VideoFramesRange({}, { ...O, isCancelled: () => true }), /cancelled/);
});

test('buildSourceDecode uses the backend key names and caps the listed indices', () => {
  const { buildSourceDecode, summarizeImport } = loadPage('buildSourceDecode', 'summarizeImport');
  const b = plain(buildSourceDecode(12000, summarizeImport(range(12000), []), ['n']));
  assert.equal(b.planned_count, 12000);
  assert.equal(b.missing_indices.length, 10000);
  assert.equal(b.missing_count, 12000);
  assert.equal(b.decode_complete, false);
  assert.match(b.decode_warning, /^Decode incomplete:/);
});

// ---------- MJPEG ----------
const jpegs = (n) => {
  const one = (i) => [0xFF, 0xD8, 0xFF, 0xDA, 0x00, 0x02, ...new Array(300).fill(0x11), i, 0xFF, 0xD9];
  const bytes = new Uint8Array(range(n).flatMap(one));
  return bytes.buffer;
};

function mjpegPage(failCalls = []) {
  const ctx = loadPage('extractMjpegFramesRangeInBrowser', 'indexMjpegSlicesInBrowser', 'summarizeImport', 'describeBudgetTruncation');
  let calls = 0;
  ctx.decodeBlobToImageData = async () => {
    const n = calls++;
    if (failCalls.includes(n)) throw new Error('bad jpeg');
    return { imageData: { width: 2, height: 2 }, nativeW: 2, nativeH: 2 };
  };
  return ctx;
}

test('mjpeg: the budget cap is reported as truncation, not loss', async () => {
  const ctx = mjpegPage();
  const buf = jpegs(5);
  const spans = ctx.indexMjpegSlicesInBrowser(buf);
  assert.equal(spans.length, 5);
  const r = await ctx.extractMjpegFramesRangeInBrowser(buf, spans, { maxFrames: 3, sourceFps: 10 });
  assert.equal(r.frames.length, 3);
  assert.equal(r.summary.complete, true);
  const t = plain(r.truncated);
  assert.deepEqual([t.count, t.first_index, t.last_index], [2, 3, 4]);
  assert.match(t.note, /Frames 4-5 .*\(frame budget 3\)/);
});

test('mjpeg: a failed JPEG decode is counted missing with a reason', async () => {
  const ctx = mjpegPage([1]);
  const buf = jpegs(4);
  const r = await ctx.extractMjpegFramesRangeInBrowser(buf, ctx.indexMjpegSlicesInBrowser(buf), { maxFrames: 10, sourceFps: 10 });
  assert.equal(r.frames.length, 3);
  assert.deepEqual(plain(r.summary.missing), [1]);
  assert.equal(r.summary.complete, false);
  assert.match(r.summary.reason, /1 JPEG frames failed to decode/);
});

test('mjpeg: a capped index makes the import incomplete', async () => {
  const ctx = mjpegPage();
  const buf = jpegs(3);
  const spans = ctx.indexMjpegSlicesInBrowser(buf, 2);
  assert.equal(spans.length, 2);
  assert.equal(spans.truncated, true);
  const r = await ctx.extractMjpegFramesRangeInBrowser(buf, spans, { maxFrames: 10, sourceFps: 10 });
  assert.equal(r.summary.complete, false);
  assert.match(r.summary.reason, /index stopped at 50000/);
  assert.equal(ctx.indexMjpegSlicesInBrowser(jpegs(2), 2).truncated, undefined);
});

// ---------- glue ----------
const fakeEl = () => ({ textContent: '', hidden: true, classList: { toggle() {}, add() {}, remove() {} }, style: {}, disabled: false });
function gluePage(...names) {
  const ctx = loadPage('reportImportShortfall', 'buildSourceDecode', 'renderDecodeWarning', 'summarizeImport', ...names);
  const els = {};
  const logs = [];
  const toasts = [];
  const banner = fakeEl();
  banner.classList.toggle = (n, on) => { if (n === 'hidden') banner.hidden = !!on; };
  els['decode-warning-banner'] = banner;
  Object.assign(ctx, {
    $: (id) => (els[id] ??= fakeEl()),
    addLog: (m, l) => logs.push([l, m]),
    showToast: (m, l) => toasts.push([l, m]),
    state: { uploadGeneration: 0, sourceDecode: null },
    els, logs, toasts, banner,
  });
  return ctx;
}

test('reportImportShortfall: a loss raises the banner, state and a toast', () => {
  const ctx = gluePage();
  const block = ctx.reportImportShortfall(ctx.summarizeImport(range(10), range(10).filter((i) => i !== 4), ['seek']), 10, ['n1'], { index_basis: 'x' });
  assert.equal(block.decode_complete, false);
  assert.equal(ctx.state.sourceDecode, block);
  assert.equal(ctx.banner.hidden, false);
  assert.match(ctx.els['decode-warning-text'].textContent, /^1 of 10 planned frames missing\./);
  assert.ok(ctx.toasts.some(([l]) => l === 'warn'));
});

test('reportImportShortfall: a budget truncation alone is info, with no banner, and stays in the block', () => {
  const ctx = gluePage();
  const trunc = { count: 6, first_index: 5, last_index: 10, budget: 5, kind: 'frame budget', note: 'Frames 6-11 of the selected range were not imported (frame budget 5).' };
  const block = ctx.reportImportShortfall(ctx.summarizeImport(range(5), range(5)), 5, [], { truncated_by_budget: trunc });
  assert.equal(block.decode_complete, true);
  assert.equal(ctx.banner.hidden, true);
  assert.equal(ctx.toasts.length, 0);
  assert.ok(ctx.logs.some(([l, m]) => l === 'INFO' && /Frames 6-11/.test(m)));
  assert.equal(ctx.state.sourceDecode.truncated_by_budget.count, 6);
});

test('a source change during the import aborts it and reports nothing under the new source', async () => {
  const ctx = gluePage('executeImportWithOptions');
  const rendered = [];
  const realRender = ctx.renderDecodeWarning;
  ctx.renderDecodeWarning = (m) => { rendered.push(m); realRender(m); };
  Object.assign(ctx, {
    closeImportRangeModal() {},
    decodeHtml5VideoFramesRange: async () => {
      ctx.state.uploadGeneration += 1; // a new file was loaded while the import ran
      return { frames: [{ width: 2, height: 2 }], frameTimes: [0], planned: [0, 1], captured: [0],
        summary: { complete: false, missing: [1], reason: 'x' }, notes: [], truncated: null, duration: 1,
        nativeW: 2, nativeH: 2, fps: 10, samplingMode: 'step', gridFps: 10, gridFpsOrigin: 'container' };
    },
  });
  Object.assign(ctx.state, {
    engineMode: 'browser', uploadedFile: { name: 'a.avi' }, uploadedBuffer: null,
    uploadedProbe: { isMjpeg: false, detectedFps: 10, fpsSource: 'container', duration: 1 },
    frames: [], pythonRunId: null,
  });
  await ctx.executeImportWithOptions({ scope: 'all', frameStep: 1, maxFrames: 10, importAll: false, targetFps: 0, maxW: 100 });
  assert.equal(ctx.state.sourceDecode, null);
  assert.deepEqual(rendered, []);
  assert.equal(ctx.state.frames.length, 0);
  assert.equal(ctx.toasts.length, 0);
});

// ---------- full-range imports ----------
for (const rvfc of [true, false]) {
  for (const end of [undefined, 2]) {
    test(`decode: a full-range import of a 2 s / 10 fps clip plans 20 frames, no phantom frame (rvfc ${rvfc}, endSec ${end})`, async () => {
      const { ctx } = makePage({ rvfc });
      const o = { maxFrames: 100, gridFps: 10, gridFpsOrigin: 'container', startSec: 0 };
      if (end !== undefined) o.endSec = end;
      const r = await ctx.decodeHtml5VideoFramesRange({}, o);
      assert.equal(r.planned.length, 20);
      assert.deepEqual(plain(r.captured), range(20));
      assert.deepEqual(shownFrames(r), range(20)); // the last real frame is not captured twice
      assert.equal(r.summary.complete, true);
      assert.equal(r.suspectedDuplicates, 0);
    });
  }
}

test('decode: a range ending mid-clip keeps its inclusive last index', async () => {
  const { ctx } = makePage({ rvfc: true });
  const r = await ctx.decodeHtml5VideoFramesRange({}, { maxFrames: 100, gridFps: 10, gridFpsOrigin: 'container', startSec: 0, endSec: 1.9 });
  assert.deepEqual(plain(r.planned), range(20));
  const r2 = await ctx.decodeHtml5VideoFramesRange({}, { ...O, endSec: 1 });
  assert.deepEqual(plain(r2.planned), range(11));
});

test('seekOnce keeps waiting when another seek has started by the time seeked fires', async () => {
  const { ctx } = makePage();
  const L = {};
  const v = { readyState: 4, seeking: true, duration: 2,
    addEventListener(n, f) { (L[n] ||= []).push(f); }, removeEventListener(n, f) { L[n] = (L[n] || []).filter((x) => x !== f); },
    set currentTime(_) { setTimeout(() => (L.seeked || []).slice().forEach((f) => f()), 0); } };
  const r = await ctx.seekOnce(v, 0.5, 30, 0);
  assert.equal(r.ok, false); // seeking stayed true, so the seek is not success
});

test('the Import Modal estimate agrees with the decoder plan', () => {
  const ctx = loadPage('updateImportModalEstimates', 'gridFrameCount');
  const els = {};
  const el = (id) => (els[id] ??= { value: '', checked: false, textContent: '', classList: { toggle() {} }, style: {} });
  const set = (v) => Object.entries(v).forEach(([k, val]) => { el(k).value = val; });
  Object.assign(ctx, {
    $: el, fmtBytes: String,
    evaluateRamGate: () => ({ level: 'ok', need: 1, budget: { bytes: 1e12, detail: '' }, reason: '' }),
    state: { engineMode: 'browser', uploadedProbe: { isMjpeg: false, duration: 2, detectedFps: 10, nativeW: 16, nativeH: 16, totalFrames: 20 } },
  });
  set({ 'imp-scope': 'all', 'imp-max-frames': '300', 'imp-step': '1', 'imp-fps': '', 'imp-max-width': '0' });
  ctx.updateImportModalEstimates();
  assert.match(els['imp-est-frames'].textContent, /Estimated import: 20 frames/);
  set({ 'imp-scope': 'time_range', 'imp-start-sec': '0', 'imp-end-sec': '1' });
  ctx.updateImportModalEstimates();
  assert.match(els['imp-est-frames'].textContent, /11 frames/);
  set({ 'imp-scope': 'frame_range', 'imp-start-frame': '1', 'imp-end-frame': '20' });
  ctx.updateImportModalEstimates();
  assert.match(els['imp-est-frames'].textContent, /20 frames/);
});

test('decode: a result video may repeat frames without being called incomplete', async () => {
  const { ctx } = makePage({ rvfc: true, frameOf: () => 7 });
  const r = await ctx.decodeHtml5VideoFramesRange({}, { ...O, repeatsExpected: true });
  assert.equal(r.suspectedDuplicates, 0);
  assert.equal(r.summary.complete, true);
});

test('a millisecond-rounded duration does not plan a frame past the end', () => {
  const { gridFrameCount } = loadPage('gridFrameCount');
  assert.equal(gridFrameCount(2.667, 15, true), 40);   // 40 frames at 15 fps
  assert.equal(gridFrameCount(2, 10, true), 20);
  assert.equal(gridFrameCount(2.05, 10, true), 21);    // a real part-frame still counts
});
