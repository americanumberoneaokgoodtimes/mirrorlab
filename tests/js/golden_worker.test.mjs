// Golden hashes of every output of the browser worker for fixed clips. They were recorded from the engine BEFORE the
// streaming rewrite; every refactor must reproduce them exactly. Re-record only on purpose: UPDATE_GOLDEN=1.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { makeClip, makeGhostClip, runWorkerPlain, hashOutputs } from './helpers/worker_plain.mjs';

const GOLDEN = new URL('./golden/worker_outputs.json', import.meta.url);
const W = 160, H = 96;
const BRANCHES = ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW', 'B3_RETINEXFORMER', 'B4_MULTIFRAME_SR', 'B5_WINDOWSEAT', 'B6_UNCERTAINTY_MAP',
  'B7_SPECTRAL_CHROMA', 'B8_GHOST_DECONV', 'B9_LENS_GLINT', 'B10_TEMPORAL_AMP', 'B11_DARK_ENVELOPE', 'B12_IR_CHANNEL_ISO'];
const SIZES = [12, 60, 61, 90];
const golden = fs.existsSync(GOLDEN) ? JSON.parse(fs.readFileSync(GOLDEN, 'utf8')) : {};
const update = process.env.UPDATE_GOLDEN === '1';

for (const n of SIZES) {
  test('worker outputs for ' + n + ' frames are byte-identical to the recorded baseline', { timeout: 280000 }, async () => {
    const { done } = await runWorkerPlain({ frames: makeClip(n, W, H), width: W, height: H, branches: BRANCHES });
    const got = hashOutputs(done);
    if (update) {
      golden[n] = got;
      fs.writeFileSync(GOLDEN, JSON.stringify(golden, null, 1));
      return;
    }
    assert.ok(golden[n], 'no recorded baseline for ' + n + ' frames');
    assert.deepEqual(Object.keys(got).sort(), Object.keys(golden[n]).sort(), 'same set of outputs');
    for (const id of Object.keys(got)) assert.deepEqual(got[id], golden[n][id], 'output ' + id);
  });
}

// B8 only writes an output when the clip holds a ghost, so it gets its own baseline.
for (const n of [30, 75]) {
  test('ghost clip of ' + n + ' frames: B1, B7 and B8 outputs are byte-identical to the recorded baseline', { timeout: 280000 }, async () => {
    const { done } = await runWorkerPlain({ frames: makeGhostClip(n, W, H), width: W, height: H, branches: ['B1_HOMOGRAPHY_RPCA', 'B7_SPECTRAL_CHROMA', 'B8_GHOST_DECONV'], params: { b8_dx: 6, b8_dy: 3, b8_alpha_auto: false, b8_alpha: 0.22 } });
    const got = hashOutputs(done);
    const key = 'ghost' + n;
    if (update) { golden[key] = got; fs.writeFileSync(GOLDEN, JSON.stringify(golden, null, 1)); return; }
    assert.ok(golden[key], 'no recorded baseline for ' + key);
    assert.deepEqual(Object.keys(got).sort(), Object.keys(golden[key]).sort(), 'same set of outputs');
    for (const id of Object.keys(got)) assert.deepEqual(got[id], golden[key][id], 'output ' + id);
  });
}
