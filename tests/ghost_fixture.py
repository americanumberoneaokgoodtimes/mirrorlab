"""Deterministic ghost fixtures from an integer formula (no RNG, no float rounding).

tests/js/ghost_fixture.mjs builds the same pixels from the same formula; both files assert the
same CHECKSUMS, so the two engines are always tested on identical frames.

Scene: a piecewise-constant hashed texture (cells of 3, 5, 9, 29 and 47 px, hard straight edges) that moves by
(7, 3) px per frame. A ghost is the same scene shifted by (dx, dy) and added with weight a:
out(x, y) = s(x, y) + a * s(x - dx, y - dy), exactly the model the Wiener deconvolution inverts.
Blur is a separable binomial [1 4 6 4 1] / 16 pass, repeated `blur` times (1 pass = sigma 1.0 px,
2 passes = 1.41, 3 passes = 1.73), applied after the ghost is added.
"""

import numpy as np

W, H, N = 320, 240, 8
_M = 0xFFFFFFFF


def _hash(ix, iy, seed):
    h = (ix * 374761393 + iy * 668265263 + seed * 1013904223) & _M
    h = ((h ^ (h >> 13)) * 1274126177) & _M
    return (h ^ (h >> 16)) & _M


def field(xs, ys):
    """Integer scene value 0..255 at integer coordinates (int64 arrays)."""
    acc = 0
    for size, seed, wt in ((3, 1, 3), (5, 2, 2), (9, 3, 2), (29, 4, 4), (47, 5, 4)):
        c = _hash(xs // size, ys // size, seed) >> 24
        acc = acc + wt * c
    return acc // 15


def _region(x0, y0, w, h):
    ys, xs = np.mgrid[y0:y0 + h, x0:x0 + w].astype(np.int64)
    return xs, ys


# Scenes (kind, seed) -> integer value 0..255 at scene coordinates. "tex" is the field above; the others
# are the hostile cases of the Task 18 review: hard-edged rectangles, periodic lattices, a window/tile grid.
def _rects(seed, count=100):
    out = []
    for i in range(count):
        g = [int(_hash(np.int64(i), np.int64(seed), np.int64(100 + j))) for j in range(5)]
        out.append((g[0] % 600, g[1] % 500, 5 + g[2] % 56, 5 + g[3] % 56, g[4] % 121 - 60))
    return out


def scene(kind, seed, xs, ys):
    if kind == "tex":
        return field(xs, ys)
    if kind == "edges":
        acc = np.zeros(xs.shape, dtype=np.int64)
        x0, y0 = int(xs.min()), int(ys.min())
        for rx, ry, rw, rh, v in _rects(seed):
            a, b = max(rx - x0, 0), max(ry - y0, 0)
            c, d = max(rx + rw - x0, 0), max(ry + rh - y0, 0)
            acc[b:d, a:c] += v  # clipped by numpy slicing at the region's far edges
        return np.clip(128 + acc, 0, 255)
    if kind == "lattice":
        p = seed
        return 40 + 130 * ((xs // p + ys // p) % 2) + (_hash(xs // 2, ys // 2, 7) % 21) - 10
    if kind == "window":
        mull = (xs % 40 < 3) | (ys % 30 < 3)
        return np.where(mull, 40, 190 + (_hash(xs // 4, ys // 4, 9) % 21) - 10)
    if kind == "mild_lattice":
        return (field(xs, ys) * 3) // 4 + 24 * ((xs // 16 + ys // 16) % 2)
    raise ValueError(kind)


def frame(t, ghosts=(), blur=0, w=W, h=H, kind="tex", seed=0, noise=0):
    """One gray frame (h, w) uint8. `ghosts` is a sequence of (dx, dy, a_percent); `noise` adds
    integer hash noise uniform in [-noise, noise] after the blur."""
    m = 2 * blur
    xs, ys = _region(7 * t - m, 3 * t - m, w + 2 * m, h + 2 * m)
    acc = 100 * scene(kind, seed, xs, ys)
    total = 100
    for dx, dy, a in ghosts:
        acc = acc + a * scene(kind, seed, xs - dx, ys - dy)
        total += a
    img = (acc + total // 2) // total
    k = np.array([1, 4, 6, 4, 1], dtype=np.int64)
    for _ in range(blur):
        hh, ww = img.shape
        tmp = sum(k[i] * img[:, i:ww - 4 + i] for i in range(5))
        tmp = (tmp + 8) // 16
        img = sum(k[i] * tmp[i:hh - 4 + i, :] for i in range(5))
        img = (img + 8) // 16
    if noise:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.int64)
        img = np.clip(img + (_hash(xx, yy, 1000 + t + 31 * seed) % (2 * noise + 1)) - noise, 0, 255)
    return img.astype(np.uint8)


def clip_gray(ghosts=(), blur=0, n=N, w=W, h=H, **kw):
    return [frame(t, ghosts, blur, w, h, **kw) for t in range(n)]


def clip_bgr(ghosts=(), blur=0, n=N, w=W, h=H, **kw):
    return [np.repeat(f[:, :, None], 3, axis=2) for f in clip_gray(ghosts, blur, n, w, h, **kw)]


# name -> (ghosts, blur, scene kwargs)
CASES = {
    "plain": ((), 0, {}),
    "ghost_12_6": (((12, 6, 35),), 0, {}),
    "ghost_m12_6": (((-12, 6, 35),), 0, {}),
    "ghost_18_0": (((18, 0, 35),), 0, {}),
    "blur2_plain": ((), 2, {}),
    "blur3_plain": ((), 3, {}),
    "blur2_ghost_12_6": (((12, 6, 35),), 2, {}),
    "blur3_ghost_12_6": (((12, 6, 35),), 3, {}),
    "double_10_5": (((10, 5, 35), (-10, -5, 35)), 0, {}),
    # hard-edged rectangle scenes without a ghost (several seeds, blur levels, noise)
    "edges_1": ((), 0, {"kind": "edges", "seed": 1}),
    "edges_2": ((), 0, {"kind": "edges", "seed": 2}),
    "edges_3": ((), 0, {"kind": "edges", "seed": 3}),
    "edges_3_b1": ((), 1, {"kind": "edges", "seed": 3}),
    "edges_2_b2": ((), 2, {"kind": "edges", "seed": 2}),
    "edges_3_noise": ((), 0, {"kind": "edges", "seed": 3, "noise": 4}),
    # periodic lattices (8, 12 and 16 px cells) and a window/tile grid, no ghost
    "lattice_8": ((), 0, {"kind": "lattice", "seed": 8}),
    "lattice_12": ((), 0, {"kind": "lattice", "seed": 12}),
    "lattice_16": ((), 0, {"kind": "lattice", "seed": 16}),
    "window": ((), 0, {"kind": "window", "seed": 0}),
    # a real ghost on hostile scenes: the result must be None or the exact offset, never another one
    "edges_ghost_12_6": (((12, 6, 35),), 0, {"kind": "edges", "seed": 1}),
    "edges_ghost_m12_6": (((-12, 6, 35),), 0, {"kind": "edges", "seed": 2}),
    "mild_lattice_ghost_12_6": (((12, 6, 35),), 0, {"kind": "mild_lattice", "seed": 0}),
    "lattice_16_ghost_12_6": (((12, 6, 35),), 0, {"kind": "lattice", "seed": 16}),
}

NO_GHOST = [k for k, v in CASES.items() if not v[0]]
# the offset a case carries (None when it has none or two symmetric ones)
TRUE_OFFSET = {
    "ghost_12_6": (12, 6), "ghost_m12_6": (-12, 6), "ghost_18_0": (18, 0), "blur2_ghost_12_6": (12, 6),
    "blur3_ghost_12_6": (12, 6), "edges_ghost_12_6": (12, 6), "edges_ghost_m12_6": (-12, 6),
    "mild_lattice_ghost_12_6": (12, 6), "lattice_16_ghost_12_6": (12, 6),
}


def case_clip(name):
    ghosts, blur, kw = CASES[name]
    return clip_gray(ghosts, blur, **kw)


def case_bgr(name):
    ghosts, blur, kw = CASES[name]
    return clip_bgr(ghosts, blur, **kw)


def checksum(clip):
    """Sum of (pixel * (1 + index mod 251)) over all frames, a cheap stable fingerprint."""
    total = 0
    for f in clip:
        flat = f.reshape(-1).astype(np.int64)
        total += int((flat * (1 + np.arange(flat.size) % 251)).sum())
    return total
