"""G-17 / plan task 19: blockiness is an on-grid / off-grid ratio on the unwarped ROI (about 1.0 when clean)."""
import numpy as np


def _blocky(seed=0, q=24):
    rng = np.random.default_rng(seed)
    base = rng.normal(128, 30, (96, 128)).astype(np.float32)
    out = base.copy()
    for y in range(0, 96, 8):
        for x in range(0, 128, 8):
            out[y:y + 8, x:x + 8] = base[y:y + 8, x:x + 8].mean() + (base[y:y + 8, x:x + 8] - base[y:y + 8, x:x + 8].mean()) / q
    return out


def test_ratio_is_near_one_for_a_clean_picture_and_large_for_a_blocky_one(M):
    rng = np.random.default_rng(1)
    clean = rng.normal(128, 30, (96, 128)).astype(np.float32)
    mask = np.ones((96, 128), bool)
    assert 0.85 < M.blockiness_ratio(clean, mask) < 1.15
    assert M.blockiness_ratio(_blocky(), mask) > 3.0


def test_ratio_ignores_pixels_outside_the_mask_and_handles_flat_or_tiny_input(M):
    img = _blocky()
    mask = np.zeros(img.shape, bool)
    mask[:, 64:] = True  # right half only
    assert M.blockiness_ratio(img, mask) > 3.0
    assert M.blockiness_ratio(np.full((96, 128), 50, np.float32), np.ones((96, 128), bool)) == 1.0
    assert M.blockiness_ratio(img[:10, :10], np.ones((10, 10), bool)) is None  # too small to have a grid
    assert M.blockiness_ratio(img, np.zeros(img.shape, bool)) is None  # nothing measured
