// Prints the browser engine's B9 result for the deterministic parity clip as JSON (see tests/test_b9_glint.py).
import { loadWorker } from '../js/harness.mjs';

const W = 440, H = 330, N = 2;
const frames = [];
for (let t = 0; t < N; t++) {
  const d = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let v = Math.round(100 + 0.05 * x + 0.03 * y);
    const r = Math.hypot(x - 220, y - 165);
    if (r >= 5 && r <= 11) v = 40;
    if (Math.abs(x - 220) <= 1 && Math.abs(y - 165) <= 1) v = 255;
    const i = (y * W + x) * 4;
    d[i] = v; d[i + 1] = v; d[i + 2] = v; d[i + 3] = 255;
  }
  frames.push(d);
}
const r = loadWorker().runLensGlintDetector(frames, W, H, 1.3, null);
process.stdout.write(JSON.stringify({ candidates: r.candidates, peakZ: r.peakZ, thresholds: r.thresholds }));
