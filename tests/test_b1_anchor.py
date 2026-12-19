"""T3.1: stabilising on the bezel ring (not the reflection-filled glass) keeps the glass registered."""

import cv2
import numpy as np
import pytest

W, H, N = 320, 240, 10
QUAD = [[90, 70], [230, 70], [230, 170], [90, 170]]


def _tex(seed, sigma=1.3):
    rng = np.random.default_rng(seed)
    t = cv2.GaussianBlur(rng.random((H, W)).astype(np.float32), (0, 0), sigma)
    t = (t - t.min()) / (t.max() - t.min())
    return t


WALL, SCENE, REFL = _tex(1), _tex(2), _tex(3)


def frame(t, shake):
    """Wall everywhere; the glass shows 45% static scene + 55% a reflection sliding 4 px per frame."""
    refl = np.roll(REFL, 4 * t, axis=1)
    img = WALL.copy()
    x0, y0, x1, y1 = QUAD[0][0], QUAD[0][1], QUAD[2][0], QUAD[2][1]
    img[y0:y1, x0:x1] = 0.45 * SCENE[y0:y1, x0:x1] + 0.55 * refl[y0:y1, x0:x1]
    img = (img * 200 + 25).astype(np.uint8)
    img = np.stack([img] * 3, axis=2)
    if shake:
        dx, dy = (t * 3) % 7, (t * 2) % 5  # frame 0 is unshaken: it is the reference
        m = np.float32([[1, 0, dx], [0, 1, dy]])
        img = cv2.warpAffine(img, m, (W, H), borderMode=cv2.BORDER_REFLECT101)
    return img


def _clip(path, shake):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"FFV1"), 10.0, (W, H))
    if not w.isOpened():
        pytest.skip("OpenCV has no lossless FFV1 writer here")
    for t in range(N):
        w.write(frame(t, shake))
    w.release()
    return path


def _stab(M, tmp_path, name, clip, anchor, mask_outside=True):
    out = M.run_b1_homography_rpca(
        clip, QUAD, tmp_path / name, {"b1_anchor": anchor, "b1_subpixel": False},
        mask_outside=mask_outside, need_rpca=False, emit_rpca_artifacts=False,
    )
    artifacts, _, _, _, stab = out
    return artifacts, [stab[i].astype(np.float32) for i in range(len(stab))]


def test_bezel_ring_registers_the_glass_better_than_the_interior_anchor(M, tmp_path):
    truth = _clip(tmp_path / "steady.avi", shake=False)
    shaky = _clip(tmp_path / "shaky.avi", shake=True)
    _, ref = _stab(M, tmp_path, "ref", truth, "interior")
    err = {}
    for mode in ("interior", "bezel_ring"):
        arts, got = _stab(M, tmp_path, mode, shaky, mode)
        err[mode] = float(np.mean([np.abs(g[8:-8, 8:-8] - r[8:-8, 8:-8]).mean() for g, r in zip(got, ref)]))
        meta = next(a for a in arts if a["id"] == "raw_baseline")["metrics"]["alignment"]
        assert meta["anchor"] == mode
    assert err["bezel_ring"] < 0.5 * err["interior"], err
    assert err["bezel_ring"] < 6.0, err


def test_auto_picks_the_ring_only_when_there_is_a_bezel(M):
    assert M.b1_resolve_anchor(None, QUAD, W, H) == "bezel_ring"
    assert M.b1_resolve_anchor("auto", [[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], W, H) == "interior"
    assert M.b1_resolve_anchor("exterior", QUAD, W, H) == "exterior"
    assert M.b1_resolve_anchor("nonsense", QUAD, W, H) == "bezel_ring"


def test_anchor_masks(M):
    ring = M.build_anchor_mask(H, W, QUAD, "bezel_ring")
    ext = M.build_anchor_mask(H, W, QUAD, "exterior")
    assert ring[120, 160] == 0 and ext[120, 160] == 0          # glass centre is excluded from both
    assert ring[65, 150] > 0 and ring[40, 150] == 0            # just outside the edge in the ring, far outside not
    assert ext[40, 150] > 0 and ext[65, 150] > 0
