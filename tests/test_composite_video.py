"""T2.8: OUT_COMPOSITE_VID must find B4 (and B5) as the right-hand video when B1's RPCA video is absent."""

from conftest import run_job, write_video


def test_b4_alone_with_composite_video_produces_the_composite(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    manifest = run_job(client, video, ["B4_MULTIFRAME_SR", "OUT_COMPOSITE_VID"])
    ids = {a["id"] for a in manifest["artifacts"]}
    assert "b4_sr" in ids
    assert "out_composite_vid" in ids, sorted(ids)
    comp = next(a for a in manifest["artifacts"] if a["id"] == "out_composite_vid")
    assert comp.get("video_rel_path")
