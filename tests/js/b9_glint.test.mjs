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
  assert.deepEqual([...Object.keys(c)].sort(), ['radius', 'score', 'source_xy', 'texture_ratio', 'x', 'y', 'z']);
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

// ---- false-positive controls: structured backgrounds must not produce candidates ----------------
const clamp = (v) => Math.max(0, Math.min(255, Math.round(v)));
function fromPlane(planes, n) { // planes: array of 3 Float32Array(W*H) per frame, offsets around 128
  return planes.map((pl) => {
    const d = new Uint8ClampedArray(W * H * 4);
    for (let p = 0; p < W * H; p++) {
      for (let c = 0; c < 3; c++) d[p * 4 + c] = clamp(128 + pl[c][p]);
      d[p * 4 + 3] = 255;
    }
    return d;
  });
}
function whiteClip(seed, sigma, n = 1) {
  const g = rng(seed);
  return fromPlane(Array.from({ length: n }, () => [0, 1, 2].map(() => Float32Array.from({ length: W * H }, () => sigma * g()))));
}
function blockClip(seed, sigDc, n = 1, bs = 8) {
  const g = rng(seed);
  const bw = Math.ceil(W / bs), bh = Math.ceil(H / bs);
  const dc = Float32Array.from({ length: bw * bh }, () => sigDc * g());
  return fromPlane(Array.from({ length: n }, () => [0, 1, 2].map(() => {
    const a = new Float32Array(W * H);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) a[y * W + x] = dc[Math.floor(y / bs) * bw + Math.floor(x / bs)] + (sigDc / 2) * g();
    return a;
  })));
}
function blurPlane(src) { // separable gaussian sigma 2, gain 4 (as cv2.GaussianBlur(sigma 2) * 4 in the Python test)
  const K = []; let s = 0;
  for (let i = -6; i <= 6; i++) { const v = Math.exp(-(i * i) / 8); K.push(v); s += v; }
  const tmp = new Float32Array(W * H), out = new Float32Array(W * H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let a = 0; for (let i = -6; i <= 6; i++) a += K[i + 6] * src[y * W + Math.min(W - 1, Math.max(0, x + i))];
    tmp[y * W + x] = a / s;
  }
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let a = 0; for (let i = -6; i <= 6; i++) a += K[i + 6] * tmp[Math.min(H - 1, Math.max(0, y + i)) * W + x];
    out[y * W + x] = 4 * a / s;
  }
  return out;
}
function blurredClip(seed, sigma) {
  const g = rng(seed);
  return fromPlane([[0, 1, 2].map(() => blurPlane(Float32Array.from({ length: W * H }, () => sigma * g())))]);
}

for (const sigma of [2, 5, 10, 20]) {
  test('white noise sigma ' + sigma + ' is rejected by z alone and by contrast', () => {
    const r = run(whiteClip(1, sigma));
    assert.equal(r.candidates.length, 0, JSON.stringify(r.candidates));
    assert.ok(r.peakZ < 8, 'peak z ' + r.peakZ);
  });
}
for (const sigDc of [5, 10, 20]) {
  test('block DC structure sigma ' + sigDc + ' is not a candidate', () => {
    const r = run(blockClip(1, sigDc));
    assert.equal(r.candidates.length, 0, JSON.stringify([r.candidates, r.peakZ, r.peakScore, r.textureFloor]));
  });
}
for (const sigma of [10, 20]) {
  test('blurred noise sigma ' + sigma + ' is not a candidate', () => {
    const r = run(blurredClip(1, sigma));
    assert.equal(r.candidates.length, 0, JSON.stringify([r.candidates, r.peakZ, r.peakScore, r.textureFloor]));
  });
}
test('the true lens is still found on moderate block texture (sigma_dc 5)', () => {
  const r = run(addLens(blockClip(1, 5)));
  assert.equal(r.candidates.length, 1, JSON.stringify(r.candidates));
  const c = r.candidates[0];
  assert.ok(Math.abs(c.x - CX) <= 4 && Math.abs(c.y - CY) <= 4);
  assert.ok(c.score >= 3 * r.textureFloor);
});
test('metrics record the texture gate', () => {
  const r = run(noiseClip());
  assert.equal(r.thresholds.texture_ratio, 3);
  assert.equal(r.thresholds.texture_pct, 99);
});

// ---- several lenses, larger lenses, small clips, disclosure --------------------------------------
function sizedNoise(w, h, n, seed, sigma = 8) {
  const g = rng(seed);
  return Array.from({ length: n }, () => {
    const d = new Uint8ClampedArray(w * h * 4);
    for (let p = 0; p < w * h; p++) {
      for (let c = 0; c < 3; c++) d[p * 4 + c] = clamp(128 + sigma * g());
      d[p * 4 + 3] = 255;
    }
    return d;
  });
}
function drawLens(frames, w, h, cx, cy, opts = {}) {
  const ring = opts.ring || [5, 11];
  for (const d of frames) {
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const r = Math.hypot(x - cx, y - cy);
      const dark = opts.disc !== undefined ? r <= opts.disc : (r >= ring[0] && r <= ring[1]);
      const centre = Math.abs(x - cx) <= 1 && Math.abs(y - cy) <= 1;
      if (dark || centre) { const v = centre ? 255 : 40; const i = (y * w + x) * 4; d[i] = v; d[i + 1] = v; d[i + 2] = v; }
    }
  }
  return frames;
}
const runSized = (frames, w, h) => worker.runLensGlintDetector(frames, w, h, 1.3, null);
const SITES = [[70, 60], [370, 70], [220, 165], [80, 270], [360, 265]];

for (const count of [2, 3, 4, 5]) {
  test(count + ' lenses on one clip are all found', () => {
    const f = sizedNoise(W, H, 4, 3);
    for (const [cx, cy] of SITES.slice(0, count)) drawLens(f, W, H, cx, cy);
    const r = runSized(f, W, H);
    assert.equal(r.candidates.length, count, JSON.stringify([r.candidates, r.textureRejected, r.textureFloor]));
    for (const [cx, cy] of SITES.slice(0, count)) {
      assert.ok(r.candidates.some(c => Math.abs(c.x - cx) <= 4 && Math.abs(c.y - cy) <= 4), cx + ',' + cy);
    }
  });
}
test('a large solid disc (R30) is found', () => {
  const r = runSized(drawLens(sizedNoise(W, H, 4, 3), W, H, CX, CY, { disc: 30 }), W, H);
  assert.equal(r.candidates.length, 1, JSON.stringify([r.candidates, r.textureRejected, r.textureFloor]));
  assert.ok(Math.abs(r.candidates[0].x - CX) <= 4 && Math.abs(r.candidates[0].y - CY) <= 4);
});
test('KNOWN LIMIT: a hollow ring R24 is reported on its arcs, not texture-rejected', () => {
  const r = runSized(drawLens(sizedNoise(W, H, 4, 3), W, H, CX, CY, { ring: [18, 24] }), W, H);
  assert.ok(r.candidates.length >= 1 && r.textureRejected.length === 0);
  for (const c of r.candidates) assert.ok(Math.hypot(c.x - CX, c.y - CY) >= 12 && Math.hypot(c.x - CX, c.y - CY) <= 30);
});
test('a 120x90 clip finds a standard lens (radii scale with width / 440)', () => {
  const r = runSized(drawLens(sizedNoise(120, 90, 4, 3), 120, 90, 60, 45), 120, 90);
  assert.equal(r.candidates.length, 1, JSON.stringify([r.candidates, r.textureRejected, r.textureFloor, r.thresholds]));
  assert.ok(Math.abs(r.candidates[0].x - 60) <= 4 && Math.abs(r.candidates[0].y - 45) <= 4);
});
test('texture/z suppression is disclosed in the metrics', () => {
  const r = run(addLens(blockClip(4, 10, 1)));
  assert.equal(r.candidates.length, 0);
  assert.ok(r.textureRejected.length > 0 && r.textureRejected[0].reason);
  assert.match(r.limits, /does not prove/);
  assert.match(r.limits, /suppressed/);
});

test('12 lenses (more than the report cap of 8) do not poison the texture floor', () => {
  const w = 880, h = 660;
  const f = sizedNoise(w, h, 2, 3);
  const sites = [];
  for (const y of [80, 330, 580]) for (let i = 0; i < 5; i++) sites.push([80 + 160 * i, y]);
  const use = sites.slice(0, 12);
  for (const [cx, cy] of use) drawLens(f, w, h, cx, cy);
  const r = runSized(f, w, h);
  assert.equal(r.peaksTotal, 12);
  assert.equal(r.textureRejected.length, 0, JSON.stringify(r.textureRejected));
  assert.equal(r.candidates.length, 8);
  assert.equal(r.omitted, 4);
  for (const c of r.candidates) assert.ok(use.some(([cx, cy]) => Math.abs(c.x - cx) <= 8 && Math.abs(c.y - cy) <= 8));
  assert.ok(r.textureFloor < 12);
});
test('limits state arc hits and the report cap', () => {
  const r = run(noiseClip());
  assert.match(r.limits, /several arc hits/);
  assert.match(r.limits, /not a lens count/);
  assert.match(r.limits, /At most 8 candidates/);
  assert.equal(r.omitted, 0);
});
