"""A failing optional branch must not discard the job, and a metric that was not computed must not read 0."""

from conftest import run_job, write_video


def test_a_failing_branch_is_recorded_and_the_others_are_still_sealed(M, client, tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("synthetic B9 failure")

    monkeypatch.setattr(M, "run_b9_lens_glint", boom)
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    manifest = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B7_SPECTRAL_CHROMA", "B9_LENS_GLINT"])

    assert [e["branch"] for e in manifest["branch_errors"]] == ["B9_LENS_GLINT"]
    assert "synthetic B9 failure" in manifest["branch_errors"][0]["error"]
    branches = {a["branch"] for a in manifest["artifacts"]}
    assert {"B1_HOMOGRAPHY_RPCA", "B7_SPECTRAL_CHROMA"} <= branches
    assert "B9_LENS_GLINT" not in branches
    # What succeeded is verifiable: the evidence bundle is still produced.
    res = client.get(f"/api/runs/{manifest['run_id']}/bundle.zip")
    assert res.status_code == 200, res.text


def test_cancellation_is_not_swallowed_by_branch_isolation(M, client, tmp_path, monkeypatch):
    def cancelled(*args, **kwargs):
        raise M.JobCancelledError("cancelled in test")

    monkeypatch.setattr(M, "run_b7_spectral_chroma", cancelled)
    video = write_video(M, tmp_path / "clip.avi", n=6, fps=15)
    import pytest

    with pytest.raises(AssertionError, match="cancelled"):
        run_job(client, video, ["B7_SPECTRAL_CHROMA"])


def test_unverified_edge_fraction_is_null_unless_b6_ran(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    without = run_job(client, video, ["B1_HOMOGRAPHY_RPCA"])
    assert without["metrics"]["unverified_edge_fraction"] is None
    with_b6 = run_job(client, video, ["B6_UNCERTAINTY_MAP"])
    assert isinstance(with_b6["metrics"]["unverified_edge_fraction"], float)
