"""T2.8: OUT_COMPOSITE_VID must find the right-hand video when B1's RPCA video is absent, or say why not."""

import pytest
from conftest import run_job, write_video


def _run(M, client, tmp_path, branches, **run_fields):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    return run_job(client, video, [*branches, "OUT_COMPOSITE_VID"], **run_fields)


def test_b12_alone_with_composite_video_produces_the_composite(M, client, tmp_path):
    manifest = _run(M, client, tmp_path, ["B12_IR_CHANNEL_ISO"])
    assert "out_composite_vid" in {a["id"] for a in manifest["artifacts"]}
    assert manifest["branch_skips"] == []


@pytest.mark.parametrize("branch", ["B6_UNCERTAINTY_MAP", "B11_DARK_ENVELOPE"])
def test_composite_without_a_comparable_video_records_why(M, client, tmp_path, branch):
    manifest = _run(M, client, tmp_path, [branch])
    assert "out_composite_vid" not in {a["id"] for a in manifest["artifacts"]}
    skips = [s for s in manifest["branch_skips"] if s["branch"] == "OUT_COMPOSITE_VID"]
    assert len(skips) == 1, manifest["branch_skips"]
    assert skips[0]["reason"] == "no_comparable_video" and skips[0]["reason_text"]
    assert manifest["branch_errors"] == []


def test_b4_alone_with_composite_video_produces_the_composite(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    manifest = run_job(client, video, ["B4_MULTIFRAME_SR", "OUT_COMPOSITE_VID"])
    ids = {a["id"] for a in manifest["artifacts"]}
    assert "b4_sr" in ids
    assert "out_composite_vid" in ids, sorted(ids)
    comp = next(a for a in manifest["artifacts"] if a["id"] == "out_composite_vid")
    assert comp.get("video_rel_path")
