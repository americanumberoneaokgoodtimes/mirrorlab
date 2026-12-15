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

/** One gray frame as a Uint8Array (h*w). ghosts: [[dx, dy, aPercent], ...] */
export function frame(t, ghosts = [], blur = 0, w = W, h = H) {
  const m = 2 * blur, rw = w + 2 * m, rh = h + 2 * m;
  let img = new Int32Array(rw * rh);
  let total = 100;
  for (const g of ghosts) total += g[2];
  for (let y = 0; y < rh; y++) for (let x = 0; x < rw; x++) {
    const fx = x + 7 * t - m, fy = y + 3 * t - m;
    let acc = 100 * field(fx, fy);
    for (const [dx, dy, a] of ghosts) acc += a * field(fx - dx, fy - dy);
    img[y * rw + x] = Math.floor((acc + Math.floor(total / 2)) / total);
  }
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
  return Uint8Array.from(img);
}

export const CASES = {
  plain: [[], 0],
  ghost_12_6: [[[12, 6, 35]], 0],
  ghost_m12_6: [[[-12, 6, 35]], 0],
  ghost_18_0: [[[18, 0, 35]], 0],
  blur2_plain: [[], 2],
  blur3_plain: [[], 3],
  blur2_ghost_12_6: [[[12, 6, 35]], 2],
  blur3_ghost_12_6: [[[12, 6, 35]], 3],
  double_10_5: [[[10, 5, 35], [-10, -5, 35]], 0],
};

/** The N frames of a case as gray planes. */
export const caseGray = (name, n = N) => {
  const [g, b] = CASES[name];
  return Array.from({ length: n }, (_, t) => frame(t, g, b));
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
