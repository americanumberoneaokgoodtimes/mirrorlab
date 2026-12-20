// One failing optional branch must not discard the run (tracker finding 21).
import test from 'node:test';
import assert from 'node:assert/strict';
import { runWorkerPlain, makeClip, hashOutputs, workerEval } from './helpers/worker_plain.mjs';

const BRANCHES = ['B1_HOMOGRAPHY_RPCA', 'B3_RETINEXFORMER', 'B6_UNCERTAINTY_MAP', 'B7_SPECTRAL_CHROMA', 'B10_TEMPORAL_AMP', 'OUT_COMPOSITE_VID'];
const run = async (n, branches = BRANCHES) => (await runWorkerPlain({ frames: makeClip(n), width: 160, height: 96, branches })).done;

/** Replace a worker function with one that throws on its `at`-th call, for the duration of fn. */
async function failing(name, at, fn) {
  const restore = workerEval(`((real, calls) => {
    ${name} = (...args) => { if (++calls >= ${at}) throw new Error('injected ${name}'); return real(...args); };
    return () => { ${name} = real; };
  })(${name}, 0)`);
  try { return await fn(); } finally { restore(); }
}

for (const n of [12, 70]) {
  test(`a failing branch is recorded and the others are unchanged (${n} frames)`, async () => {
    const good = await run(n);
    assert.deepEqual(good.branchErrors, []);
    const bad = await failing('runSpectralChromaFrame', 3, () => run(n));
    assert.deepEqual(bad.branchErrors, [{ branch: 'B7_SPECTRAL_CHROMA', error: 'injected runSpectralChromaFrame' }]);
    const expected = hashOutputs(good);
    delete expected.b7_spectral;
    assert.deepEqual(hashOutputs(bad), expected);
  });
}

test('B6 failing part way leaves no partial numbers', async () => {
  await run(12);  // load the worker
  const bad = await failing('computeUncertaintyMapRgba', 3, () => run(12));
  assert.equal(bad.branchErrors[0].branch, 'B6_UNCERTAINTY_MAP');
  assert.equal(bad.unverifiedFraction, null);
  assert.deepEqual(bad.perFrameRatios, []);
  assert.ok(!bad.outputs.some((o) => o.id === 'b6_uncertainty'));
});

test('the composite never names a failed branch', async () => {
  await run(12);
  const bad = await failing('runMultiScaleRetinexRgba', 1, () => run(12, ['B3_RETINEXFORMER', 'B7_SPECTRAL_CHROMA', 'OUT_COMPOSITE_VID']));
  assert.equal(bad.branchErrors[0].branch, 'B3_RETINEXFORMER');
  assert.equal(bad.compositeRightId, 'b7_spectral');
});
