"""Audit items R-01 (times in the viewer come from the file) and R-02 (B6 never reports a false 0.0)."""

import shutil
import subprocess

import pytest

from conftest import run_job, write_video

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


def test_b6_with_unreadable_input_reports_none_not_zero(M, tmp_path):
    bad = tmp_path / "x.png"
    bad.write_bytes(b"not an image")
    items, ratio, per_frame = M.run_b6_uncertainty(bad, bad, "t", tmp_path / "out")
    assert items == [] and ratio is None and per_frame == []


def test_video_info_constant_rate_source_and_result(M, client, tmp_path):
    manifest = run_job(client, write_video(M, tmp_path / "c.mp4", 12, 15.0), ["B1_HOMOGRAPHY_RPCA"])
    run_id = manifest["run_id"]
    info = client.get(f"/api/runs/{run_id}/video_info", params={"path": "00_source/c.mp4"}).json()
    assert info["timing_basis"] == "container_fps" and info["fps"] > 0 and "times" not in info


@needs_ffmpeg
def test_video_info_variable_rate_source_carries_file_timestamps(M, client, tmp_path):
    path = tmp_path / "vfr.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=20", "-frames:v", "40",
         "-vf", r"setpts='if(lt(N\,20)\,N/20\,1+(N-20)/4)/TB'", "-fps_mode", "vfr", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-bf", "0", str(path)],
        check=True,
    )
    run_id = run_job(client, path, ["B1_HOMOGRAPHY_RPCA"])["run_id"]
    info = client.get(f"/api/runs/{run_id}/video_info", params={"path": "00_source/vfr.mp4"}).json()
    assert info["timing_basis"] == "pts"
    assert len(info["times"]) == info["count"] == 40
    assert info["times"][20] == 1.0 and info["times"][21] == 1.25


def test_b2_divergence_map_is_on_a_fixed_scale_and_flags_noise(M, tmp_path):
    import cv2
    import numpy as np

    rng = np.random.default_rng(1)
    base = cv2.GaussianBlur(rng.integers(0, 255, (240, 320, 3), dtype=np.uint8), (0, 0), 2)

    def clip(move, sigma):
        frames = []
        for t in range(12):
            f = base.astype(np.float32)
            if move:
                f[60:160, 80:240] = np.roll(base[60:160, 80:240], t, axis=1)
            f += rng.normal(0, sigma, f.shape)
            frames.append(np.clip(f, 0, 255).astype(np.uint8))
        return frames

    hw = {"cuda_available": False}
    still = M.run_b2_optical_flow(clip(False, 6), tmp_path / "a", hw, {})[0]["metrics"]
    moving = M.run_b2_optical_flow(clip(True, 2), tmp_path / "b", hw, {})[0]["metrics"]
    assert still["low_signal"] is True and moving["low_signal"] is False
    assert still["divergence_p99"] < moving["divergence_p99"]
    assert still["display_full_scale"] == moving["display_full_scale"]
