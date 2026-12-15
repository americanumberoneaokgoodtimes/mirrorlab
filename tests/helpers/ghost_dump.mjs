// Prints the browser engine's ghost results for the deterministic fixtures as JSON (see tests/test_ghost.py).
import { loadWorker } from '../js/harness.mjs';
import { CASES, caseGray, checksum, toRgba, W, H } from '../js/ghost_fixture.mjs';

const worker = loadWorker();
const checksums = {}, estimates = {};
for (const name of Object.keys(CASES)) {
  const gray = caseGray(name);
  checksums[name] = checksum(gray);
  estimates[name] = worker.estimateGhost(toRgba(gray), W, H, null, {});
}
const frame = toRgba(caseGray('ghost_m12_6'))[2];
const dec = worker.deconvolveGhostWienerPy(frame, W, H, -12, 6, 0.22);
const deconvolved = [];
for (let i = 0; i < W * H; i++) deconvolved.push(dec[i * 4]);
process.stdout.write(JSON.stringify({ checksums, estimates, deconvolved }));
