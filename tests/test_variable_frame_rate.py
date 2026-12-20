"""Audit item G-09: on variable-frame-rate footage, times and ranges come from the file's timestamps, not index / fps."""

import shutil
import subprocess

import pytest

from conftest import run_job, write_video

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


@pytest.fixture
def vfr(tmp_path):
    """40 frames: the first 20 at 20 fps (0 to 0.95 s), the other 20 at 4 fps (1.0 to 5.75 s)."""
    path = tmp_path / "vfr.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=20", "-frames:v", "40",
         "-vf", r"setpts='if(lt(N\,20)\,N/20\,1+(N-20)/4)/TB'", "-fps_mode", "vfr", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-bf", "0", str(path)],
        check=True,
    )
    return path


def test_times_and_range_follow_the_timestamps(M, vfr):
    frames, meta = M.decode_media_frames(vfr, start_sec=2.0, end_sec=4.0)
    assert meta["timing_basis"] == "pts"
    # 2.0 s is frame 24 and 4.0 s is frame 32; index / average fps would have picked other frames
    assert meta["selected_frame_indices"] == list(range(24, 33))
    assert meta["selected_frame_times"][:3] == [2.0, 2.25, 2.5]
    assert (meta["range_start_sec"], meta["range_end_sec"]) == (2.0, 4.0)
    assert len(frames) == 9


def test_a_start_past_the_last_timestamp_is_refused(M, vfr):
    with pytest.raises(ValueError, match="past the end"):
        M.decode_media_frames(vfr, start_sec=9.0)


def test_constant_rate_files_are_untouched(M, tmp_path):
    path = write_video(M, tmp_path / "cfr.mp4", 12, 29.97)
    assert M._variable_rate_timestamps(path) is None
    _, meta = M.decode_media_frames(path)
    assert meta["timing_basis"] == "constant_rate"


def test_the_manifest_states_the_timing_basis(client, vfr):
    decode = run_job(client, vfr, ["B1_HOMOGRAPHY_RPCA"], start_sec=1.0)["source_decode"]
    assert decode["timing_basis"] == "pts"
    assert decode["analyzed_start_frame"] == 20 and decode["analyzed_start_sec"] == 1.0
