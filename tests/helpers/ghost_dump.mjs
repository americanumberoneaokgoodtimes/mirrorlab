// Prints the browser engine's ghost results for the deterministic fixtures as JSON (see tests/test_ghost.py).
import { loadWorker } from '../js/harness.mjs';
import { CASES, caseGray, checksum, toRgba, W, H } from '../js/ghost_fixture.mjs';

const worker = loadWorker();
const checksums = {}, estimates = {}, details = {};
for (const name of Object.keys(CASES)) {
  const gray = caseGray(name);
  checksums[name] = checksum(gray);
  details[name] = {};
  estimates[name] = worker.estimateGhost(toRgba(gray), W, H, null, details[name]);
}
const frame = toRgba(caseGray('ghost_m12_6'))[2];
const dec = worker.deconvolveGhostWienerPy(frame, W, H, -12, 6, 0.22);
const deconvolved = [];
for (let i = 0; i < W * H; i++) deconvolved.push(dec[i * 4]);
const lat = caseGray('lattice_16')[0];
const sg = worker.ghostSignRatios([Float64Array.from(lat)], [0], W, H, 0, 24, 0.3, null);
const sign_test = { positive: sg.per[0][0], negative: sg.per[1][0] };
process.stdout.write(JSON.stringify({ checksums, estimates, details, deconvolved, sign_test }));
