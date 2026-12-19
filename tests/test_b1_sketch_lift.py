"""T3.3: sketch_lift_rpca: static clips are rank 1, and one flash frame cannot move the sparse threshold."""

import numpy as np

H, W = 24, 32


def _scene():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    base = 100 + 40 * np.sin(xx / 5.0) * np.cos(yy / 4.0)
    return np.clip(np.stack([base, base * 0.9, base * 0.8], axis=2), 0, 255).astype(np.uint8)


def _lift(M, frames):
    store = M.FrameStore(frames=list(frames))
    sketch = np.stack([f.reshape(-1, 3).astype(np.float32) for f in frames])  # T x p x 3
    return M.sketch_lift_rpca(store, sketch, 1.0, want_display=False)


def test_static_clip_is_rank_one(M):
    res = _lift(M, [_scene() for _ in range(10)])
    assert res["info"]["rank_per_channel"] == [1, 1, 1]
    assert all(q.shape[1] == 1 for q in res["Q"])


def test_flash_on_the_middle_frame_does_not_skew_tau(M):
    rng = np.random.default_rng(3)
    base = [np.clip(_scene().astype(np.int16) + rng.integers(-3, 4, (H, W, 3)), 0, 255).astype(np.uint8)
            for _ in range(21)]
    clean = _lift(M, base)["tau"]
    flashed = list(base)
    flashed[10] = np.full((H, W, 3), 255, np.uint8)  # the exact middle frame
    skewed = _lift(M, flashed)["tau"]
    # one of seven sampled frames is bad: the median of per-frame medians ignores it
    for a, b in zip(clean, skewed):
        assert abs(a - b) / a < 0.35, (clean, skewed)
