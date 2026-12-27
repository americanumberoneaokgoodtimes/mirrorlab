// OUT_COMPOSITE_VID picks a right-hand video from the outputs that exist, or records why it cannot.
import test from 'node:test';
import assert from 'node:assert/strict';
import { runWorkerPlain } from './helpers/worker_plain.mjs';

const width = 160, height = 120;
const frames = Array.from({ length: 8 }, (_, i) => {
  const f = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const p = (y * width + x) * 4;
      const v = ((x >> 2) * 37 + (y >> 2) * 91 + (Math.abs(x - 50 - i) < 4 && Math.abs(y - 60) < 4 ? 200 : 0)) % 256;
      f[p] = v; f[p + 1] = (v * 3) % 256; f[p + 2] = (v * 7) % 256; f[p + 3] = 255;
    }
  }
  return f;
});

const run = async (branch) => (await runWorkerPlain({ frames, width, height, branches: [branch, 'OUT_COMPOSITE_VID'] })).done;

test('B12 alone is compared', async () => {
  const done = await run('B12_IR_CHANNEL_ISO');
  assert.equal(done.compositeRightId, 'b12_ir_channel');
  assert.equal(done.branchSkips.length, 0);
});

for (const branch of ['B6_UNCERTAINTY_MAP', 'B11_DARK_ENVELOPE']) {
  test(`${branch} alone records why there is no comparison video`, async () => {
    const done = await run(branch);
    assert.equal(done.compositeRightId, null);
    assert.equal(done.branchSkips.length, 1);
    assert.equal(done.branchSkips[0].branch, 'OUT_COMPOSITE_VID');
    assert.equal(done.branchSkips[0].reason, 'no_comparable_video');
  });
}
