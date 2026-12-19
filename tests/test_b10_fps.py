"""T3.8: B10 cutoffs are in Hz, so a 2 Hz flicker is amplified alike at 15 and 60 fps."""

import math

import numpy as np
import pytest


def _flicker(n, fps, hz=2.0, amp=20.0):
    return [
        np.full((16, 16, 3), 128 + amp * math.sin(2 * math.pi * hz * t / fps), np.float32).astype(np.uint8)
        for t in range(n)
    ]


def _energy(M, tmp_path, name, fps, band="mid"):
    frames = _flicker(int(fps * 4), fps)
    res = M.run_b10_temporal_amp(frames, tmp_path / name, {"b10_band": band, "b10_gain": 8}, fps=fps)
    return res[0]["metrics"]["mean_temporal_energy"]


def test_alpha_matches_old_weights_at_15_fps(M):
    assert M.b10_ema_alpha(M.B10_FAST_HZ, 15.0) == pytest.approx(0.45, abs=0.01)
    assert M.b10_ema_alpha(M.B10_SLOW_HZ, 15.0) == pytest.approx(0.14, abs=0.01)
    assert M.b10_tap_span(15.0) == 1 and M.b10_tap_span(60.0) == 4


@pytest.mark.parametrize("band", ["mid", "high"])
def test_same_flicker_same_response_at_15_and_60_fps(M, tmp_path, band):
    e15 = _energy(M, tmp_path, "a", 15.0, band)
    e60 = _energy(M, tmp_path, "b", 60.0, band)
    assert e15 > 0.5 and e60 > 0.5
    assert abs(e15 - e60) / max(e15, e60) < 0.25, (e15, e60)


def test_low_band_has_no_startup_transient(M, tmp_path):
    # a constant clip must give zero 'low' energy (frame-0 initialisation used to be fine here, but a clip
    # whose first frame is an outlier produced a large transient)
    frames = [np.full((16, 16, 3), 200, np.uint8)] + [np.full((16, 16, 3), 100, np.uint8) for _ in range(29)]
    res = M.run_b10_temporal_amp(frames, tmp_path / "c", {"b10_band": "low", "b10_gain": 8}, fps=15.0)
    # initialising from frame 0 would start the smoother at 200 and decay over ~10 frames
    assert res[0]["metrics"]["mean_temporal_energy"] < 6.0
