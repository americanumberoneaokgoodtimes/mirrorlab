import test from 'node:test';
import assert from 'node:assert/strict';
import { loadWorker } from './harness.mjs';

const W = 440, H = 330, N = 4, CX = 220, CY = 165;

// Deterministic gaussian noise (mulberry32 + Box-Muller), as RGBA frames.
function rng(seed) {
  let a = seed >>> 0;
  const u = () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  return () => Math.sqrt(-2 * Math.log(u() + 1e-12)) * Math.cos(2 * Math.PI * u());
}
function noiseClip(seed = 1, sigma = 8) {
  const g = rng(seed);
  const frames = [];
  for (let t = 0; t < N; t++) {
    const d = new Uint8ClampedArray(W * H * 4);
    for (let p = 0; p < W * H; p++) {
      for (let c = 0; c < 3; c++) d[p * 4 + c] = Math.round(128 + sigma * g());
      d[p * 4 + 3] = 255;
    }
    frames.push(d);
  }
  return frames;
}
function paint(frames, test, rgb) {
  for (const d of frames) {
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      if (test(x, y)) { const i = (y * W + x) * 4; d[i] = rgb[0]; d[i + 1] = rgb[1]; d[i + 2] = rgb[2]; }
    }
  }
  return frames;
}
const addLens = (f) => {
  paint(f, (x, y) => { const r = Math.hypot(x - CX, y - CY); return r >= 5 && r <= 11; }, [40, 40, 40]);
  return paint(f, (x, y) => Math.abs(x - CX) <= 1 && Math.abs(y - CY) <= 1, [255, 255, 255]);
};
const addColour = (f) => {
  // RGB with luminance 128 and high chroma.
  const base = [255, 160, 40];
  const lum = 0.299 * base[0] + 0.587 * base[1] + 0.114 * base[2];
  const rgb = base.map(v => Math.min(255, Math.round(v * 128 / lum)));
  return paint(f, (x, y) => Math.abs(x - CX) <= 12 && Math.abs(y - CY) <= 12, rgb);
};
const worker = loadWorker();
const run = (frames, rectToSource) => worker.runLensGlintDetector(frames, W, H, 1.3, rectToSource);
const apply = (M, x, y) => { const w = M[6] * x + M[7] * y + M[8]; return [(M[0] * x + M[1] * y + M[2]) / w, (M[3] * x + M[4] * y + M[5]) / w]; };
const inv3 = (m) => {
  const [a, b, c, d, e, f, g, h, i] = m;
  const A = e * i - f * h, B = -(d * i - f * g), C = d * h - e * g;
  const det = a * A + b * B + c * C;
  return [A, -(b * i - c * h), b * f - c * e, B, a * i - c * g, -(a * f - c * d), C, -(a * h - b * g), a * e - b * d].map(v => v / det);
};

test('a pure noise clip has no lens candidates', () => {
  const r = run(noiseClip());
  assert.equal(r.candidates.length, 0, JSON.stringify(r.candidates));
});

test('a dark ring with a bright 3 px centre is found exactly once', () => {
  const r = run(addLens(noiseClip()));
  assert.equal(r.candidates.length, 1, JSON.stringify(r.candidates));
  const c = r.candidates[0];
  assert.ok(Math.abs(c.x - CX) <= 4 && Math.abs(c.y - CY) <= 4);
  assert.ok(c.z >= 8 && c.score >= 12);
  assert.deepEqual([...Object.keys(c)].sort(), ['radius', 'score', 'source_xy', 'x', 'y', 'z']);
});

test('source_xy maps back through the inverse homography', () => {
  const srcToRect = [0.8, 0.1, -30, -0.05, 0.9, -20, 1e-4, 2e-4, 1];
  const rectToSource = inv3(srcToRect);
  const r = run(addLens(noiseClip()), rectToSource);
  const c = r.candidates[0];
  const [ex, ey] = apply(rectToSource, c.x, c.y);
  assert.ok(Math.abs(c.source_xy[0] - ex) <= 2 && Math.abs(c.source_xy[1] - ey) <= 2);
  const [bx, by] = apply(srcToRect, c.source_xy[0], c.source_xy[1]);
  assert.ok(Math.abs(bx - CX) <= 4 && Math.abs(by - CY) <= 4);
});

test('saturated colour alone is not a candidate', () => {
  const r = run(addColour(noiseClip()));
  assert.equal(r.candidates.length, 0, JSON.stringify(r.candidates));
});

test('metrics record thresholds and the radius scale', () => {
  const r = run(noiseClip());
  assert.equal(r.thresholds.z_min, 8);
  assert.equal(r.thresholds.contrast_min, 12);
  assert.equal(r.thresholds.radii_scale, 1);
  assert.deepEqual([...r.thresholds.radii], [6, 12, 20]);
});
