"""T3.5: B3 luminance Retinex (no colour shift, no per-frame flicker) and checkpoint architecture selection."""

import cv2
import numpy as np
import pytest

W, H, N = 160, 120, 30


def _clip():
    """Dim, noisy, tinted scene with a lamp that sweeps across and a vivid colour patch that never moves."""
    rng = np.random.default_rng(7)
    base = np.zeros((H, W, 3), np.float32)
    base[:] = (14, 20, 30)  # BGR, a warm dim wall
    base[70:100, 20:50] = (10, 30, 60)  # red-ish patch
    frames = []
    yy, xx = np.mgrid[0:H, 0:W]
    for t in range(N):
        f = base + rng.normal(0, 1.2, base.shape).astype(np.float32)
        cx = 20 + t * 4
        lamp = np.exp(-(((xx - cx) ** 2 + (yy - 30) ** 2) / (2 * 6.0 ** 2)))[:, :, None] * 230.0
        frames.append(np.clip(f + lamp, 0, 255).astype(np.uint8))
    return frames


def _lifted(M, tmp_path, frames, **params):
    items, _store = M.run_b3_retinex(tmp_path / "kf", tmp_path / "b3", {}, params, video_frames=frames, fps=15.0)
    assert items
    item = items[0]
    cap = cv2.VideoCapture(str(item["video_path"]))
    out = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        out.append(fr)
    cap.release()
    return item, out


def test_luma_retinex_does_not_shift_colour_or_flicker(M, tmp_path):
    frames = _clip()
    item, out = _lifted(M, tmp_path, frames, b3_gamma=1.35)
    assert len(out) == N
    assert item["metrics"]["retinex_backend"] == "MSR-Luma-Float32"
    # patch hue: the B:G:R ratios of the red patch are kept (per-channel Retinex used to flatten them)
    src_p = np.mean([f[75:95, 25:45].reshape(-1, 3).mean(0) for f in frames], axis=0)
    out_p = np.mean([f[75:95, 25:45].reshape(-1, 3).mean(0) for f in out], axis=0)
    src_ratio = src_p / src_p.sum()
    out_ratio = out_p / out_p.sum()
    assert np.abs(src_ratio - out_ratio).max() < 0.06, (src_ratio, out_ratio)
    # the patch is brighter than the source: it is a lift, not a copy
    assert out_p.mean() > 1.5 * src_p.mean()
    # flicker: frame-to-frame change of the mean of a region the lamp never reaches
    bg = [float(f[100:118, 100:158].mean()) for f in out]
    jitter = float(np.mean(np.abs(np.diff(bg))))
    assert jitter < 2.0, jitter


def test_the_envelope_is_what_removes_the_flicker(M):
    frames = _clip()
    own, env, prev = [], [], None
    for f in frames:
        r = M.b3_luma_retinex(f)
        lo, hi = M.b3_limits(r)
        own.append(float(M.b3_render(f, r, lo, hi, 1.35)[100:118, 100:158].mean()))
        prev = M.b3_smooth_limits(prev, lo, hi)
        env.append(float(M.b3_render(f, r, prev[0], prev[1], 1.35)[100:118, 100:158].mean()))
    d_env, d_own = np.abs(np.diff(env)).mean(), np.abs(np.diff(own)).mean()
    assert d_env < 0.85 * d_own, (d_env, d_own)


class _FakeArch:
    """Stands in for RetinexFormer: only the deep (stage=3) variant has the checkpoint's keys."""

    seen: list = []

    def __init__(self, in_channels, out_channels, n_feat, stage, num_blocks):
        self.stage = stage
        _FakeArch.seen.append(stage)

    def load_state_dict(self, sd, strict=True):
        if self.stage != 3:
            raise RuntimeError(f"size mismatch for stage {self.stage}\n  more detail")


class _FakeMod:
    RetinexFormer = _FakeArch


def test_checkpoint_architecture_is_selected_not_assumed(M):
    _FakeArch.seen.clear()
    model, cfg = M.build_retinexformer(_FakeMod, {}, "SDSD_indoor.pth")
    assert cfg["stage"] == 3 and model.stage == 3
    assert _FakeArch.seen[0] == 1  # the published configuration is tried first


def test_no_fitting_architecture_is_reported(M, monkeypatch):
    monkeypatch.setitem(M.CKPT_ARCH_CONFIGS, "SID.pth", [{"n_feat": 40, "stage": 1, "num_blocks": [1, 2, 2]}])
    with pytest.raises(RuntimeError, match=r"no architecture fits SID.pth.*stage=1"):
        M.build_retinexformer(_FakeMod, {}, "SID.pth")


def test_every_allowed_checkpoint_has_an_architecture_entry(M):
    assert set(M.CKPT_ARCH_CONFIGS) == set(M.ALLOWED_RETINEX_CKPTS)
