// Deterministic ghost fixtures from an integer formula; the same formula as tests/ghost_fixture.py
// (both assert the same CHECKSUMS). See that file for the model.
export const W = 320, H = 240, N = 8;

const hash = (ix, iy, seed) => {
  let h = (Math.imul(ix, 374761393) + Math.imul(iy, 668265263) + Math.imul(seed, 1013904223)) >>> 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177) >>> 0;
  return (h ^ (h >>> 16)) >>> 0;
};
const field = (x, y) => {
  let acc = 0;
  for (const [size, seed, wt] of [[3, 1, 3], [5, 2, 2], [9, 3, 2], [29, 4, 4], [47, 5, 4]]) {
    acc += wt * (hash(Math.floor(x / size), Math.floor(y / size), seed) >>> 24);
  }
  return Math.floor(acc / 15);
};

const mod = (a, n) => ((a % n) + n) % n;

const rectsOf = (seed, count = 100) => {
  const out = [];
  for (let i = 0; i < count; i++) {
    const g = [0, 1, 2, 3, 4].map((j) => hash(i, seed, 100 + j));
    out.push([g[0] % 600, g[1] % 500, 5 + (g[2] % 56), 5 + (g[3] % 56), (g[4] % 121) - 60]);
  }
  return out;
};
const rectCache = new Map();

/** Fills a region (x0, y0, w, h) of the scene `kind` with integer values 0..255 (Int32Array, row-major). */
function sceneRegion(kind, seed, x0, y0, w, h) {
  const out = new Int32Array(w * h);
  if (kind === 'edges') {
    if (!rectCache.has(seed)) rectCache.set(seed, rectsOf(seed));
    for (const [rx, ry, rw, rh, v] of rectCache.get(seed)) {
      const a = Math.max(rx - x0, 0), b = Math.max(ry - y0, 0);
      const c = Math.min(Math.max(rx + rw - x0, 0), w), d = Math.min(Math.max(ry + rh - y0, 0), h);
      for (let y = b; y < d; y++) for (let x = a; x < c; x++) out[y * w + x] += v;
    }
    for (let i = 0; i < out.length; i++) out[i] = Math.min(255, Math.max(0, 128 + out[i]));
    return out;
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const fx = x0 + x, fy = y0 + y;
      let v;
      if (kind === 'tex') v = field(fx, fy);
      else if (kind === 'lattice') v = 40 + 130 * (mod(Math.floor(fx / seed) + Math.floor(fy / seed), 2)) + (hash(Math.floor(fx / 2), Math.floor(fy / 2), 7) % 21) - 10;
      else if (kind === 'window') v = (mod(fx, 40) < 3 || mod(fy, 30) < 3) ? 40 : 190 + (hash(Math.floor(fx / 4), Math.floor(fy / 4), 9) % 21) - 10;
      else if (kind === 'mild_lattice') v = Math.floor((field(fx, fy) * 3) / 4) + 24 * mod(Math.floor(fx / 16) + Math.floor(fy / 16), 2);
      else throw new Error('unknown scene ' + kind);
      out[y * w + x] = v;
    }
  }
  return out;
}

/** One gray frame as a Uint8Array (h*w). ghosts: [[dx, dy, aPercent], ...]; kw: {kind, seed, noise}. */
export function frame(t, ghosts = [], blur = 0, w = W, h = H, kw = {}) {
  const kind = kw.kind || 'tex', seed = kw.seed || 0, noise = kw.noise || 0;
  const m = 2 * blur, rw = w + 2 * m, rh = h + 2 * m;
  const x0 = 7 * t - m, y0 = 3 * t - m;
  let total = 100;
  for (const g of ghosts) total += g[2];
  const acc = sceneRegion(kind, seed, x0, y0, rw, rh).map((v) => 100 * v);
  for (const [dx, dy, a] of ghosts) {
    const sh = sceneRegion(kind, seed, x0 - dx, y0 - dy, rw, rh);
    for (let i = 0; i < acc.length; i++) acc[i] += a * sh[i];
  }
  let img = new Int32Array(rw * rh);
  for (let i = 0; i < img.length; i++) img[i] = Math.floor((acc[i] + Math.floor(total / 2)) / total);
  const K = [1, 4, 6, 4, 1];
  let cw = rw, ch = rh;
  for (let p = 0; p < blur; p++) {
    const nw = cw - 4, tmp = new Int32Array(nw * ch);
    for (let y = 0; y < ch; y++) for (let x = 0; x < nw; x++) {
      let s = 0;
      for (let i = 0; i < 5; i++) s += K[i] * img[y * cw + x + i];
      tmp[y * nw + x] = Math.floor((s + 8) / 16);
    }
    const nh = ch - 4, out = new Int32Array(nw * nh);
    for (let y = 0; y < nh; y++) for (let x = 0; x < nw; x++) {
      let s = 0;
      for (let i = 0; i < 5; i++) s += K[i] * tmp[(y + i) * nw + x];
      out[y * nw + x] = Math.floor((s + 8) / 16);
    }
    img = out; cw = nw; ch = nh;
  }
  if (noise) {
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const n = (hash(x, y, 1000 + t + 31 * seed) % (2 * noise + 1)) - noise;
      img[y * w + x] = Math.min(255, Math.max(0, img[y * w + x] + n));
    }
  }
  return Uint8Array.from(img);
}

// name -> [ghosts, blur, scene kwargs]; the same table as tests/ghost_fixture.py
export const CASES = {
  plain: [[], 0, {}],
  ghost_12_6: [[[12, 6, 35]], 0, {}],
  ghost_m12_6: [[[-12, 6, 35]], 0, {}],
  ghost_18_0: [[[18, 0, 35]], 0, {}],
  blur2_plain: [[], 2, {}],
  blur3_plain: [[], 3, {}],
  blur2_ghost_12_6: [[[12, 6, 35]], 2, {}],
  blur3_ghost_12_6: [[[12, 6, 35]], 3, {}],
  double_10_5: [[[10, 5, 35], [-10, -5, 35]], 0, {}],
  edges_1: [[], 0, { kind: 'edges', seed: 1 }],
  edges_2: [[], 0, { kind: 'edges', seed: 2 }],
  edges_3: [[], 0, { kind: 'edges', seed: 3 }],
  edges_3_b1: [[], 1, { kind: 'edges', seed: 3 }],
  edges_2_b2: [[], 2, { kind: 'edges', seed: 2 }],
  edges_3_noise: [[], 0, { kind: 'edges', seed: 3, noise: 4 }],
  lattice_8: [[], 0, { kind: 'lattice', seed: 8 }],
  lattice_12: [[], 0, { kind: 'lattice', seed: 12 }],
  lattice_16: [[], 0, { kind: 'lattice', seed: 16 }],
  window: [[], 0, { kind: 'window', seed: 0 }],
  edges_ghost_12_6: [[[12, 6, 35]], 0, { kind: 'edges', seed: 1 }],
  edges_ghost_m12_6: [[[-12, 6, 35]], 0, { kind: 'edges', seed: 2 }],
  mild_lattice_ghost_12_6: [[[12, 6, 35]], 0, { kind: 'mild_lattice', seed: 0 }],
  lattice_16_ghost_12_6: [[[12, 6, 35]], 0, { kind: 'lattice', seed: 16 }],
};
export const NO_GHOST = Object.keys(CASES).filter((k) => !CASES[k][0].length);
export const TRUE_OFFSET = {
  ghost_12_6: [12, 6], ghost_m12_6: [-12, 6], ghost_18_0: [18, 0], blur2_ghost_12_6: [12, 6],
  blur3_ghost_12_6: [12, 6], edges_ghost_12_6: [12, 6], edges_ghost_m12_6: [-12, 6],
  mild_lattice_ghost_12_6: [12, 6], lattice_16_ghost_12_6: [12, 6],
};

/** The N frames of a case as gray planes. */
export const caseGray = (name, n = N) => {
  const [g, b, kw] = CASES[name];
  return Array.from({ length: n }, (_, t) => frame(t, g, b, W, H, kw));
};

/** Gray planes as RGBA frames (the page's frame format). */
export const toRgba = (grays) => grays.map((g) => {
  const d = new Uint8ClampedArray(g.length * 4);
  for (let i = 0; i < g.length; i++) { d[i * 4] = d[i * 4 + 1] = d[i * 4 + 2] = g[i]; d[i * 4 + 3] = 255; }
  return d;
});

export function checksum(clip) {
  let total = 0n;
  for (const f of clip) {
    let s = 0;
    for (let i = 0; i < f.length; i++) s += f[i] * (1 + (i % 251));
    total += BigInt(s);
  }
  return Number(total);
}
