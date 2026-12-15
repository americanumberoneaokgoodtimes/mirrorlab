// Prints the browser engine's B9 result for the deterministic parity clip as JSON (see tests/test_b9_glint.py).
import { loadWorker } from '../js/harness.mjs';

const W = 440, H = 330, N = 2;
const frames = [];
for (let t = 0; t < N; t++) {
  const d = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let r = 90 + ((x * 3 + y * 5 + 7 * t) % 23) * 2;
    let g = 120 + ((x * 4 + y * 7 + 3 * t) % 19) * 2;
    let b = 60 + ((x * 5 + y * 3 + 5 * t) % 29) * 2;
    const dd = Math.hypot(x - 220, y - 165);
    if (dd >= 5 && dd <= 11) { r = 40; g = 40; b = 40; }
    if (Math.abs(x - 220) <= 1 && Math.abs(y - 165) <= 1) { r = 255; g = 255; b = 255; }
    const i = (y * W + x) * 4;
    d[i] = r; d[i + 1] = g; d[i + 2] = b; d[i + 3] = 255;
  }
  frames.push(d);
}
const r = loadWorker().runLensGlintDetector(frames, W, H, 1.3, null);
process.stdout.write(JSON.stringify({ candidates: r.candidates, textureRejected: r.textureRejected, peakZ: r.peakZ, thresholds: r.thresholds }));
