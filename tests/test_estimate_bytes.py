"""T2.7: the pre-decode RAM estimate follows the trim range and no longer returns zero for raw MJPEG."""

import numpy as np
from conftest import write_video


def test_time_range_limits_the_estimated_frames(M, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=60, fps=10, w=160, h=120)  # 6 s
    full = M.estimate_decode_bytes(video, 0 or M.MAX_ANALYSIS_FRAMES, 1, None, None)
    trimmed = M.estimate_decode_bytes(video, M.MAX_ANALYSIS_FRAMES, 1, None, None, start_sec=1.0, end_sec=2.0)
    assert full[3] == 60
    assert trimmed[3] == 11  # frames 10..20 inclusive
    assert trimmed[0] < full[0]
    assert (trimmed[1], trimmed[2]) == (160, 120)


def test_end_beyond_the_clip_is_clamped(M, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=20, fps=10)
    est = M.estimate_decode_bytes(video, M.MAX_ANALYSIS_FRAMES, 1, None, None, start_sec=0.0, end_sec=999.0)
    assert est[3] == 20


def test_raw_mjpeg_is_estimated_not_skipped(M, tmp_path):
    rng = np.random.default_rng(1)
    path = tmp_path / "clip.mjpg"
    with open(path, "wb") as fh:
        for i in range(12):
            frame = rng.integers(0, 256, (96, 128, 3), dtype=np.uint8)
            ok, buf = M.cv2.imencode(".jpg", frame)
            assert ok
            fh.write(buf.tobytes())
    need, w, h, n = M.estimate_decode_bytes(path, M.MAX_ANALYSIS_FRAMES, 1, None, None)
    assert (w, h) == (128, 96)
    assert need > 0
    assert 8 <= n <= 16  # extrapolated from the mean slice size


def test_there_is_no_frame_cap_on_an_import(M, tmp_path):
    """A clip longer than the old 2000-frame cap is imported whole; only the RAM gate can refuse it."""
    video = write_video(M, tmp_path / "long.avi", n=2300, fps=30, w=32, h=24)
    assert M.estimate_decode_bytes(video, 0, 1, None, None)[3] == 2300
    frames, _info = M.decode_media_frames(video, max_frames=0)
    assert len(frames) == 2300
    assert len(M.decode_media_frames(video, max_frames=2100)[0]) == 2100


def test_unknown_length_stream_estimates_up_to_unreported_cap(M, tmp_path):
    """R-08: an unreadable/unknown-length stream is budgeted at MAX_UNREPORTED_STREAM_FRAMES, not 2000."""
    # Force _probe_dims_fallback to return known dims with total=0 (unknown length).
    orig = M._probe_dims_fallback
    M._probe_dims_fallback = lambda _p: (320, 240, 0, 25.0)
    try:
        dummy = tmp_path / "stream.mkv"
        dummy.write_bytes(b"not-a-real-mkv")
        _, _, _, n = M.estimate_decode_bytes(dummy, M.MAX_ANALYSIS_FRAMES, 1, None, None)
        assert n == M.MAX_UNREPORTED_STREAM_FRAMES
    finally:
        M._probe_dims_fallback = orig
