// Audit V-02: the browser engine aligns by a +-10 px translation; when frames hit that limit it must say so.
import test from 'node:test';
import assert from 'node:assert/strict';
import { runWorkerPlain, makeClip } from './helpers/worker_plain.mjs';

const W = 160, H = 96;
function panClip(n, stepPx) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const d = new Uint8ClampedArray(W * H * 4), s = i * stepPx;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const p = (y * W + x) * 4, u = x + s;
      const b = 120 + 55 * Math.sin(u / 7.3) * Math.cos(y / 6.1) + 35 * Math.sin((u + 2 * y) / 13) + ((u * 31 + y * 17) % 11);
      d[p] = b; d[p + 1] = b * 0.9; d[p + 2] = b * 0.8 + 20; d[p + 3] = 255;
    }
    out.push(d);
  }
  return out;
}
const run = async (frames) => (await runWorkerPlain({ frames, width: W, height: H, branches: ['B1_HOMOGRAPHY_RPCA'] })).done;
const alignment = (done) => done.outputs.find((o) => o.id === 'raw_baseline').metrics.alignment;

test('a pan beyond the search window is reported in the warnings and the alignment metrics', async () => {
  const done = await run(panClip(12, 6));  // the 12th frame is 66 px from the reference
  assert.ok(done.warnings.some((w) => /at most 10 px/.test(w)), JSON.stringify(done.warnings));
  const a = alignment(done);
  assert.equal(a.search_radius_px, 10);
  assert.ok(a.frames_at_search_bound >= 5, `frames at the bound: ${a.frames_at_search_bound}`);
});

test('a small shake inside the window and a static clip raise no such warning', async () => {
  const shake = await run(panClip(12, 0.5));  // up to 5.5 px of drift: well inside the window
  assert.ok(!shake.warnings.some((w) => /at most 10 px/.test(w)), JSON.stringify(shake.warnings));
  const still = await run(makeClip(12));
  assert.ok(!still.warnings.some((w) => /at most 10 px/.test(w)));
  assert.equal(alignment(still).frames_at_search_bound, 0);
});
