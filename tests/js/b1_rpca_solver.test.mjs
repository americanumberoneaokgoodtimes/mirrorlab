import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

// T3.2: IALM start values and the robust anchor projection in the browser engine.
const W = 40, H = 30, N = W * H;
const scene = (p) => {
  const x = p % W, y = (p / W) | 0;
  return 110 + 40 * Math.sin(x / 6) * Math.cos(y / 5) + 0.3 * x;
};
// (A block that crawls 0.5 px per frame is nearly static, which RPCA, Python's included, absorbs into L.)
// A bright 10x8 block sliding across rows 11..18, one position per frame (a large reflection).
const blockX = (t) => (t * 7) % 31;  // jumps around, so no pixel is covered for long
function clip(T) {
  const frames = [];
  for (let t = 0; t < T; t++) {
    const f = new Float32Array(N * 3);
    const bx = blockX(t);
    for (let p = 0; p < N; p++) {
      const x = p % W, y = (p / W) | 0;
      const over = x >= bx && x < bx + 10 && y >= 11 && y < 19;
      const v = over ? 250 : scene(p);
      f[p * 3] = f[p * 3 + 1] = f[p * 3 + 2] = v;
    }
    frames.push(f);
  }
  return frames;
}

test('IALM converges within 20 iterations and separates the moving block', () => {
  const ctx = loadWorker();
  const T = 14;
  const { L, solve } = ctx.rpcaIalmChannel(clip(T), N, T, 0, 1.0, 20, 0);
  assert.ok(solve.converged, `residual ${solve.finalResidual} after ${solve.iterations} iterations`);
  assert.ok(solve.iterations <= 20);
  // low-rank part is the static scene at a pixel the block crosses (average over frames, tolerance of a few levels)
  const p = 14 * W + 36;
  let mean = 0;
  for (let t = 0; t < T; t++) mean += L[p * T + t] / T;
  assert.ok(Math.abs(mean - scene(p)) < 8, `L mean ${mean} vs scene ${scene(p)}`);
});

test('anchor-basis projection (T > 60) keeps the moving block out of L', () => {
  const ctx = loadWorker();
  const T = 72;
  const frames = clip(T);
  const { L, mode } = ctx.rpcaChannelAdaptive(frames, N, T, 0, 0.5, 20, 0);
  assert.match(mode, /anchor-basis/);
  // pixels on the block's path, at frames where the block sits on them: L must stay near the scene, not near 250
  let worst = 0;
  for (let t = 0; t < T; t += 6) {
    const bx = blockX(t);
    const p = 14 * W + bx + 5;
    worst = Math.max(worst, Math.abs(L[p * T + t] - scene(p)));
  }
  assert.ok(worst < 25, `worst deviation of L on the block ${worst}`);
});

test('solveSmallSystem solves and rejects a singular system', () => {
  const ctx = loadWorker();
  const x = ctx.solveSmallSystem(Float64Array.from([2, 1, 1, 3]), Float64Array.from([3, 5]), 2);
  assert.ok(Math.abs(x[0] - 0.8) < 1e-9 && Math.abs(x[1] - 1.4) < 1e-9);
  assert.equal(ctx.solveSmallSystem(Float64Array.from([1, 2, 2, 4]), Float64Array.from([1, 2]), 2), null);
});
