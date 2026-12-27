// Runs the browser engine's B4 on raw BGR frames from a file and writes its BGR output frames
// (see tests/test_b4_parity.py). argv: input, output, width, height, frame count, sharpness.
import fs from 'node:fs';
import { loadWorker } from '../js/harness.mjs';

const [input, output] = process.argv.slice(2, 4);
const [w, h, n, sharp] = process.argv.slice(4).map(Number);
const raw = fs.readFileSync(input);
const frames = Array.from({ length: n }, (_, t) => {
  const f = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < w * h; i++) {
    const s = (t * w * h + i) * 3;
    f[i * 4] = raw[s + 2]; f[i * 4 + 1] = raw[s + 1]; f[i * 4 + 2] = raw[s]; f[i * 4 + 3] = 255;
  }
  return f;
});
const res = loadWorker().runB4MultiFrameSRVideoPy(frames, w, h, sharp);
const out = [];
for (const f of res.frames) {
  const bgr = Buffer.alloc((f.length / 4) * 3);
  for (let i = 0; i < f.length / 4; i++) { bgr[i * 3] = f[i * 4 + 2]; bgr[i * 3 + 1] = f[i * 4 + 1]; bgr[i * 3 + 2] = f[i * 4]; }
  out.push(bgr);
}
fs.writeFileSync(output, Buffer.concat(out));
