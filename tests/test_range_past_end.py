"""A range that starts past the end of the source must fail, not silently analyse the last frame."""

import pytest

from conftest import run_job, write_video


@pytest.fixture
def clip(M, tmp_path):
    return write_video(M, tmp_path / "clip.mp4", 20, 15.0)


@pytest.mark.parametrize("extra", [{"start_sec": 100.0, "end_sec": 200.0}, {"start_frame": 500}])
def test_job_refuses_a_range_past_the_end(client, clip, extra):
    with pytest.raises(AssertionError, match="past the end of the source"):
        run_job(client, clip, ["B1_HOMOGRAPHY_RPCA"], **extra)


def test_a_range_that_only_ends_past_the_end_runs_and_records_what_was_analysed(client, clip):
    decode = run_job(client, clip, ["B1_HOMOGRAPHY_RPCA"], start_frame=2, end_frame=10_000)["source_decode"]
    assert decode["analyzed_start_frame"] == 2
    assert decode["analyzed_end_frame"] < 10_000
