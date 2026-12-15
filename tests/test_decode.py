"""decode_media_frames: long clips must be decoded sequentially, never by per-index seek."""

import pytest
from conftest import read_frame_code, write_video

LONG_CLIP_FRAMES = 2700  # more than the old 2500-frame sequential span: it seeked every index


class CaptureProxy:
    """Plain wrapper around a real cv2.VideoCapture (subclassing the native type crashed the
    interpreter in a later GC pass). Counts set() calls; can make grab() fail."""

    def __init__(self, real, calls, fail_grab=False):
        self._real, self._calls, self._fail_grab = real, calls, fail_grab

    def set(self, prop, value):
        self._calls.append((prop, value))
        return self._real.set(prop, value)

    def grab(self):
        return False if self._fail_grab else self._real.grab()

    def __getattr__(self, name):
        return getattr(self._real, name)


def patch_capture(M, monkeypatch, **proxy_kwargs):
    calls = []
    real_cls = M.cv2.VideoCapture
    monkeypatch.setattr(M.cv2, "VideoCapture", lambda *a, **k: CaptureProxy(real_cls(*a, **k), calls, **proxy_kwargs))
    return calls


def test_long_clip_autofit_decodes_sequentially_without_seeking(M, tmp_path, monkeypatch):
    video = write_video(M, tmp_path / "long.avi", LONG_CLIP_FRAMES, 30, code_frames=True)
    seek_counter = patch_capture(M, monkeypatch)
    frames, meta = M.decode_media_frames(video, max_frames=30, sampling_mode="autofit")
    assert seek_counter == []
    assert meta["seek_fallback"] is False
    assert len(frames) == 30
    assert [read_frame_code(f) for f in frames] == meta["selected_frame_indices"]
    assert meta["selected_frame_indices"][-1] == LONG_CLIP_FRAMES - 1


def test_failed_sequential_decode_falls_back_to_seek_and_says_so(M, tmp_path, monkeypatch):
    video = write_video(M, tmp_path / "short.avi", 40, 30, code_frames=True)
    patch_capture(M, monkeypatch, fail_grab=True)
    frames, meta = M.decode_media_frames(video, max_frames=5, sampling_mode="autofit")
    assert meta["seek_fallback"] is True
    assert [read_frame_code(f) for f in frames] == meta["selected_frame_indices"]
