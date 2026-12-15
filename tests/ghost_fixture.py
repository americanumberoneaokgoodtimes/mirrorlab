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


def frame(t, ghosts=(), blur=0, w=W, h=H):
    """One gray frame (h, w) uint8. `ghosts` is a sequence of (dx, dy, a_percent)."""
    m = 2 * blur
    xs, ys = _region(7 * t - m, 3 * t - m, w + 2 * m, h + 2 * m)
    acc = 100 * field(xs, ys)
    total = 100
    for dx, dy, a in ghosts:
        acc = acc + a * field(xs - dx, ys - dy)
        total += a
    img = (acc + total // 2) // total
    k = np.array([1, 4, 6, 4, 1], dtype=np.int64)
    for _ in range(blur):
        hh, ww = img.shape
        tmp = sum(k[i] * img[:, i:ww - 4 + i] for i in range(5))
        tmp = (tmp + 8) // 16
        img = sum(k[i] * tmp[i:hh - 4 + i, :] for i in range(5))
        img = (img + 8) // 16
    return img.astype(np.uint8)


def clip_gray(ghosts=(), blur=0, n=N, w=W, h=H):
    return [frame(t, ghosts, blur, w, h) for t in range(n)]


def clip_bgr(ghosts=(), blur=0, n=N, w=W, h=H):
    return [np.repeat(f[:, :, None], 3, axis=2) for f in clip_gray(ghosts, blur, n, w, h)]


# name -> (ghosts, blur)
CASES = {
    "plain": ((), 0),
    "ghost_12_6": (((12, 6, 35),), 0),
    "ghost_m12_6": (((-12, 6, 35),), 0),
    "ghost_18_0": (((18, 0, 35),), 0),
    "blur2_plain": ((), 2),
    "blur3_plain": ((), 3),
    "blur2_ghost_12_6": (((12, 6, 35),), 2),
    "blur3_ghost_12_6": (((12, 6, 35),), 3),
    "double_10_5": (((10, 5, 35), (-10, -5, 35)), 0),
}


def case_clip(name):
    ghosts, blur = CASES[name]
    return clip_gray(ghosts, blur)


def checksum(clip):
    """Sum of (pixel * (1 + index mod 251)) over all frames, a cheap stable fingerprint."""
    total = 0
    for f in clip:
        flat = f.reshape(-1).astype(np.int64)
        total += int((flat * (1 + np.arange(flat.size) % 251)).sum())
    return total
