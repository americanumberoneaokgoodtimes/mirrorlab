// The streaming run (clips over 60 frames) must give the same bytes as the whole-clip run, in less memory, and the
// pieces around it (lazy frame lists, chunked outputs, the B11 histogram, the RAM gate) must behave as documented.
import test from 'node:test';
import assert from 'node:assert/strict';
import v8 from 'node:v8';
import vm from 'node:vm';
import { loadWorker, loadPage, workerSourceText } from './harness.mjs';
import { makeClip, makeGhostClip, runWorkerPlain, hashOutputs, setMessageHook } from './helpers/worker_plain.mjs';

const worker = loadWorker();
const page = loadPage('makeMemoryOutputStore', 'makeOutputAssembler', 'STREAM_MIN_FRAMES', 'STREAM_FIXED_BYTES_PER_PIXEL', 'estimateBrowserBytes', 'maxBrowserFramesWithin');

// ---- lazy frame lists -------------------------------------------------------------------------------------------
test('a lazy frame list reads like an array and recomputes a frame the cache dropped', () => {
  const calls = [];
  const list = worker.makeLazyFrames(10, (i) => { calls.push(i); return new Uint8Array([i]); }, 2);
  assert.equal(list.length, 10);
  assert.ok(Array.isArray(list));
  assert.equal(list[3][0], 3);
  assert.equal(list[3][0], 3);                         // cache hit
  assert.deepEqual(calls, [3]);
  list[4]; list[5];                                    // pushes 3 out of a 2-frame cache
  list[3];
  assert.deepEqual(calls, [3, 4, 5, 3]);
  assert.equal(list[10], undefined);
  assert.deepEqual(Array.from(list.slice(2, 5), (f) => f[0]), [2, 3, 4]);
  assert.deepEqual(Array.from(list.slice(-2), (f) => f[0]), [8, 9]);
  assert.deepEqual(Array.from(list.map((f, i) => f[0] + i)), [0, 2, 4, 6, 8, 10, 12, 14, 16, 18]);
  let sum = 0; for (const f of list) sum += f[0]; assert.equal(sum, 45);
  assert.equal(list.isLazyFrames, true);
});

test('an array method the list does not implement works on a full copy and is counted', () => {
  const stats = worker.self.__mlLazyStats;
  const before = stats.fallbacks;
  const list = worker.makeLazyFrames(5, (i) => new Uint8Array([i]), 2);
  assert.deepEqual(Array.from(list.filter((f) => f[0] % 2 === 0), (f) => f[0]), [0, 2, 4]);
  assert.equal(stats.fallbacks, before + 1);
});

// ---- B11 histogram ----------------------------------------------------------------------------------------------
test('the B11 histogram picks the same element as sorting, for every rank rule', () => {
  let seed = 7;
  const rnd = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed >>> 24; };
  for (const n of [1, 2, 3, 7, 30, 61]) {
    const w = 5, h = 4, frames = [];
    for (let t = 0; t < n; t++) { const f = new Uint8ClampedArray(w * h * 4); for (let i = 0; i < f.length; i++) f[i] = i % 4 === 3 ? 255 : rnd(); frames.push(f); }
    for (const pct of [2, 10, 17, 30]) {
      const got = worker.temporalPercentileRgba(frames, w, h, pct);
      const k = worker.b11Rank(n, pct);
      for (let p = 0; p < w * h; p++) for (let c = 0; c < 3; c++) {
        const col = frames.map((f) => f[p * 4 + c]).sort((a, b) => a - b);
        assert.equal(got[p * 4 + c], col[k], `n=${n} pct=${pct} px=${p} ch=${c}`);
      }
      assert.equal(got[3], 255);
    }
  }
});

// ---- chunked outputs ---------------------------------------------------------------------------------------------
test('the assembler puts chunked outputs back and passes an ordinary result through untouched', () => {
  const asm = page.makeOutputAssembler();
  const f = (v) => new Uint8ClampedArray([v, v, v, 255]);
  assert.equal(asm.accept({ type: 'progress' }), false);
  assert.equal(asm.accept({ type: 'output_still', id: 'a', still: f(9) }), true);
  assert.equal(asm.accept({ type: 'output_frames', id: 'a', start: 2, frames: [f(3), f(4)] }), true);
  assert.equal(asm.accept({ type: 'output_frames', id: 'a', start: 0, frames: [f(1), f(2)] }), true);
  assert.equal(asm.accept({ type: 'output_still', id: 'b', still: f(7) }), true);
  const done = asm.finish({ type: 'done', streamed: true, outputs: [{ id: 'a', videoFrameCount: 4 }, { id: 'b', videoFrameCount: 0 }] });
  assert.deepEqual(Array.from(done.outputs[0].videoFrames, (x) => x[0]), [1, 2, 3, 4]);
  assert.equal(done.outputs[0].still[0], 9);
  assert.equal(done.outputs[1].videoFrames, null);
  assert.equal(done.outputs[1].still[0], 7);
  const plain = { type: 'done', outputs: [{ id: 'z', still: f(1), videoFrames: [f(1)] }] };
  assert.equal(page.makeOutputAssembler().finish(plain), plain);
});

// ---- RAM gate -----------------------------------------------------------------------------------------------------
test('the page and the worker agree on where streaming starts', () => {
  const m = /const B1_ANCHOR_LIMIT = (\d+);/.exec(workerSourceText());
  assert.ok(m, 'B1_ANCHOR_LIMIT in the worker');
  assert.equal(page.STREAM_MIN_FRAMES, Number(m[1]) + 1);
});

test('a streamed clip costs far less per frame than a whole-clip run, and the fit search is exact', () => {
  const w = 960, h = 540, branches = 6;
  const whole = page.estimateBrowserBytes(page.STREAM_MIN_FRAMES - 1, w, h, branches);
  const streamed = page.estimateBrowserBytes(page.STREAM_MIN_FRAMES, w, h, branches);
  assert.equal(whole.streamed, false);
  assert.equal(streamed.streamed, true);
  assert.ok(streamed.perFrame < whole.perFrame, 'per-frame cost drops');
  assert.ok(streamed.pipelineBytes - 0 < whole.pipelineBytes * 1.5, 'no cliff at the boundary');
  for (const gb of [1, 2, 4, 8]) {
    const budget = gb * 2 ** 30;
    const fit = page.maxBrowserFramesWithin(budget, w, h, branches);
    assert.ok(fit >= 1);
    assert.ok(page.estimateBrowserBytes(fit, w, h, branches).pipelineBytes <= budget, `${gb} GB: ${fit} fits`);
    assert.ok(page.estimateBrowserBytes(fit + 1, w, h, branches).pipelineBytes > budget || fit + 1 === page.STREAM_MIN_FRAMES, `${gb} GB: ${fit + 1} does not`);
  }
  assert.equal(page.maxBrowserFramesWithin(Infinity, w, h, branches), Infinity);
  assert.equal(page.maxBrowserFramesWithin(1, w, h, branches), 0);
});

// ---- streamed run == whole-clip run ---------------------------------------------------------------------------------
const ALL = ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW', 'B3_RETINEXFORMER', 'B4_MULTIFRAME_SR', 'B5_WINDOWSEAT', 'B6_UNCERTAINTY_MAP',
  'B7_SPECTRAL_CHROMA', 'B8_GHOST_DECONV', 'B9_LENS_GLINT', 'B10_TEMPORAL_AMP', 'B11_DARK_ENVELOPE', 'B12_IR_CHANNEL_ISO'];

for (const [label, make, n, branches, params] of [
  ['one frame over the limit, every branch', makeClip, 61, ALL, {}],
  ['a ghost clip with a forced offset', makeGhostClip, 66, ['B1_HOMOGRAPHY_RPCA', 'B7_SPECTRAL_CHROMA', 'B8_GHOST_DECONV'], { b8_dx: 6, b8_dy: 3, b8_alpha_auto: false, b8_alpha: 0.22 }],
  ['B6 auditing the low-rank frames', makeClip, 63, ['B1_HOMOGRAPHY_RPCA', 'B6_UNCERTAINTY_MAP'], { b6_candidate: 'b1_rpca' }],
  ['a stride that thins the clip below the limit falls back to the whole-clip run', makeClip, 40, ['B1_HOMOGRAPHY_RPCA', 'B7_SPECTRAL_CHROMA'], {}],
]) {
  test('streamed == whole: ' + label, { timeout: 280000 }, async () => {
    const frames = make(n, 160, 96);
    const on = await runWorkerPlain({ frames, width: 160, height: 96, branches, params: { ...params, stream_mode: 'on' } });
    const stats = worker.self.__mlLazyStats; void stats;
    const off = await runWorkerPlain({ frames, width: 160, height: 96, branches, params: { ...params, stream_mode: 'off' } });
    assert.equal(on.streamed, n > 60, 'stream mode ' + (n > 60 ? 'on' : 'off'));
    assert.equal(off.streamed, false);
    assert.equal(globalThis.self.__mlLazyStats.fallbacks, 0, 'no branch fell back to copying the whole clip');
    const a = hashOutputs(on.done), b = hashOutputs(off.done);
    assert.deepEqual(Object.keys(a).sort(), Object.keys(b).sort());
    for (const id of Object.keys(b)) assert.deepEqual(a[id], b[id], 'output ' + id);
  });
}

// ---- memory ---------------------------------------------------------------------------------------------------------
test('the streamed run needs well under the whole-clip run\'s memory', { timeout: 280000 }, async () => {
  v8.setFlagsFromString('--expose-gc');
  const gc = vm.runInNewContext('gc');
  const W = 240, H = 144, n = 70;
  const measure = async (mode) => {
    const frames = makeClip(n, W, H);
    let peak = 0;
    const cur = () => { const m = process.memoryUsage(); return m.heapUsed + m.arrayBuffers; };
    setMessageHook((m) => {
      // The page would take each chunk and hand it on; keep none here so only the worker's own footprint is measured.
      if (m.type === 'output_frames') m.frames = null;
      if (m.type === 'output_still') m.still = null;
      if (m.type === 'progress' || m.type === 'log') { gc(); peak = Math.max(peak, cur()); }
    });
    gc();
    const base = cur();
    await runWorkerPlain({ frames, width: W, height: H, branches: ['B1_HOMOGRAPHY_RPCA', 'B7_SPECTRAL_CHROMA'], params: { stream_mode: mode }, assemble: false });
    setMessageHook(null);
    return peak - base;
  };
  const whole = await measure('off');
  const streamed = await measure('on');
  assert.ok(streamed < whole * 0.7, `streamed ${(streamed / 1048576).toFixed(0)} MB vs whole ${(whole / 1048576).toFixed(0)} MB`);
});
