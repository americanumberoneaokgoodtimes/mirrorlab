// Timing of the browser engine's worker branches on a synthetic clip (G-17 / plan task 39). Not a test: node --test does
// not run files named bench.mjs.   node tests/js/bench.mjs [frames] [width] [height] [repeat]
// The worker runs in plain global scope (helpers/worker_plain.mjs), not the vm context where lookups are 10-100x slower.
// Wall-clock on a phone swings with other apps and throttling: compare versions in one session, take the minimum.
import { runWorkerPlain, makeClip } from './helpers/worker_plain.mjs';

const [frames = 32, W = 160, H = 96, repeat = 2] = process.argv.slice(2).map(Number);
const clip = makeClip(frames, W, H);
const rows = [
  ['B1', ['B1_HOMOGRAPHY_RPCA']],
  ['B1+B2', ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW']],
  ['B1+B4', ['B1_HOMOGRAPHY_RPCA', 'B4_MULTIFRAME_SR']],
  ['B1+B6', ['B1_HOMOGRAPHY_RPCA', 'B6_UNCERTAINTY_MAP']],
  ['B1+B8', ['B1_HOMOGRAPHY_RPCA', 'B8_GHOST_DECONV']],
];
console.log(`clip ${frames} frames ${W}x${H}, min of ${repeat} runs, node ${process.version}`);
await runWorkerPlain({ frames: clip, width: W, height: H, branches: ['B1_HOMOGRAPHY_RPCA'] });  // warm-up: the first run pays JIT compilation
for (const [label, branches] of rows) {
  let best = Infinity;
  for (let r = 0; r < repeat; r++) {
    const t0 = process.cpuUsage();
    await runWorkerPlain({ frames: clip, width: W, height: H, branches, params: label === 'B1+B8' ? { b8_dx: 6, b8_dy: 3 } : {} });
    const u = process.cpuUsage(t0);
    best = Math.min(best, (u.user + u.system) / 1e6);
  }
  console.log(`${label.padEnd(7)}${best.toFixed(2)} s CPU (whole job; B1 is part of every row)`);
}
