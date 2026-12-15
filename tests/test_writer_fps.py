import json
import subprocess

import numpy as np
import pytest


def _frames(n=6):
    return [np.full((64, 64, 3), 20 * i, np.uint8) for i in range(n)]


def _rate(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
         "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)["streams"][0]["r_frame_rate"]


@pytest.mark.parametrize("fps,expected", [(240, "240/1"), (200, "200/1"), (15, "15/1")])
def test_h264_writer_keeps_high_fps(M, tmp_path, fps, expected):
    p = tmp_path / "o.mp4"
    with M.H264Writer(p, fps) as w:
        for f in _frames():
            w.write(f)
    assert _rate(p) == expected


def test_streamed_output_keeps_240_fps(M, tmp_path):
    p = tmp_path / "s.mp4"
    with M.StreamedOutput(p, 240.0, total=6) as out:
        for f in _frames():
            out.add(f)
        out.finish()
    assert _rate(p) == "240/1"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, 0.0, 0.05, 1000.5, 5000])
def test_h264_writer_rejects_invalid_fps(M, tmp_path, bad):
    with pytest.raises(ValueError):
        M.H264Writer(tmp_path / "x.mp4", bad)


def test_h264_writer_accepts_bounds(M, tmp_path):
    assert M.H264Writer(tmp_path / "a.mp4", 0.1).fps == 0.1
    assert M.H264Writer(tmp_path / "b.mp4", 1000).fps == 1000.0


def test_opencv_fallback_keeps_fps(M, tmp_path, monkeypatch):
    import cv2
    monkeypatch.setattr(M, "_ffmpeg_has_libx264", lambda: False)
    p = tmp_path / "cv.mp4"
    with M.H264Writer(p, 240) as w:
        for f in _frames():
            w.write(f)
    cap = cv2.VideoCapture(str(p))
    assert round(cap.get(cv2.CAP_PROP_FPS)) == 240
