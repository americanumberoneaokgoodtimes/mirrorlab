"""B1 RPCA: b1_rpca is the pure low-rank frame, b1_display is a separate EXPLORATORY enhancement, and
B7/B9 read the stabilised frames. Worker twin: tests/js/b1_rpca.test.mjs (same scene, same checks)."""

import cv2
import numpy as np
import pytest

from conftest import run_job

W, H, N = 160, 120, 12  # clip size and frame count for the separation test
MARGIN = 12


def static_scene():
    """A smooth, textured wall (smooth, so ORB finds no keypoints and the alignment is the identity)."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    base = 110 + 40 * np.sin(xx / 9.0) * np.cos(yy / 7.0) + 0.25 * xx
    scene = np.stack([base, base * 0.9 + 12 * np.sin(yy / 5.0), base * 0.8 + 20], axis=2)
    return np.clip(scene, 0, 255).astype(np.uint8)


def overlay_box(i, n=N):
    """The moving overlay of frame i: a block of W/13 px sliding left to right (shared with the worker test)."""
    bs = round(W / 13)
    x = round(i * (W - bs) / max(1, n - 1))
    y = round(H * 0.42)
    return x, y, bs


def write_clip(path, n=N, overlay=True):
    # FFV1 is lossless: the 3/255 budget is for the algorithm, not for a lossy codec.
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"FFV1"), 10.0, (W, H))
    if not writer.isOpened():
        pytest.skip("OpenCV has no lossless FFV1 writer here")
    scene = static_scene()
    for i in range(n):
        f = scene.copy()
        if overlay:
            x, y, bs = overlay_box(i, n)
            f[y:y + bs, x:x + bs] = (250, 250, 250)
        writer.write(f)
    writer.release()
    return path


def run_b1(M, tmp_path, video, branches_params=None, **kw):
    quad = [[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]]
    warnings: list[str] = []
    out = M.run_b1_homography_rpca(
        video, quad, tmp_path / "b1", {"b1_subpixel": False, **(branches_params or {})},
        mask_outside=False, warnings=warnings, **kw,
    )
    return out, warnings


def by_id(artifacts):
    return {a["id"]: a for a in artifacts}


def test_b1_rpca_is_the_static_scene_without_the_moving_overlay(M, tmp_path):
    clip = write_clip(tmp_path / "overlay.avi")
    (artifacts, _, rpca_store, _, stab), warnings = run_b1(M, tmp_path, clip)
    assert warnings == []
    assert len(rpca_store) == len(stab) == N
    scene = static_scene().astype(np.int32)
    rh, rw = rpca_store[0].shape[:2]
    scene = cv2.resize(scene.astype(np.uint8), (rw, rh), interpolation=cv2.INTER_LINEAR).astype(np.int32)
    m = MARGIN
    worst = max(
        int(np.abs(rpca_store[t].astype(np.int32)[m:-m, m:-m] - scene[m:-m, m:-m]).max()) for t in range(N)
    )
    # the overlay is in every stabilised frame at up to 250 levels; none of it may reach L
    assert worst <= 3, worst
    art = by_id(artifacts)["b1_rpca"]
    png = cv2.imread(str(art["path"])).astype(np.int32)
    assert int(np.abs(png[m:-m, m:-m] - scene[m:-m, m:-m]).max()) <= 3


def test_b1_rpca_metrics_report_what_the_solver_did(M, tmp_path):
    clip = write_clip(tmp_path / "overlay.avi")
    (artifacts, *_), _ = run_b1(M, tmp_path, clip)
    metrics = by_id(artifacts)["b1_rpca"]["metrics"]
    assert isinstance(metrics["iterations"], int) and 1 <= metrics["iterations"] <= metrics["max_iter"]
    assert isinstance(metrics["converged"], bool)
    # converged is true exactly when the stopping tolerance was met before the iteration cap
    assert metrics["converged"] == (metrics["final_residual"] < metrics["tolerance"])
    if not metrics["converged"]:
        assert metrics["iterations"] == metrics["max_iter"]
    assert metrics["residual_scale"] >= 1.0
    assert by_id(artifacts)["b1_sparse"]["metrics"]["residual_scale"] == metrics["residual_scale"]
    assert "sparse residual (reflections and moving objects)" in by_id(artifacts)["b1_sparse"]["title"]


def test_b1_display_is_a_separate_exploratory_enhancement(M, tmp_path):
    clip = write_clip(tmp_path / "overlay.avi")
    (artifacts, *_), _ = run_b1(M, tmp_path, clip)
    arts = by_id(artifacts)
    assert arts["b1_display"]["tier"] == "EXPLORATORY"
    assert "EXPLORATORY" in arts["b1_display"]["title"]
    assert arts["b1_rpca"]["tier"] == "FORENSIC"
    low = cv2.imread(str(arts["b1_rpca"]["path"]))
    shown = cv2.imread(str(arts["b1_display"]["path"]))
    assert low.shape == shown.shape and np.abs(low.astype(int) - shown.astype(int)).mean() > 3.0
    assert arts["b1_display"]["metrics"]["consumed_by"] == "no analysis branch"


def test_fewer_than_eight_frames_warns_that_separation_is_not_meaningful(M, tmp_path):
    clip = write_clip(tmp_path / "short.avi", n=5)
    (artifacts, *_), warnings = run_b1(M, tmp_path, clip)
    assert len(warnings) == 1 and "not meaningful" in warnings[0] and "5 frame" in warnings[0]
    metrics = by_id(artifacts)["b1_rpca"]["metrics"]
    assert metrics["separation_meaningful"] is False and metrics["warning"] == warnings[0]


def test_b7_and_b9_receive_the_stabilised_frames_and_nothing_reads_the_display(M, client, tmp_path, monkeypatch):
    clip = write_clip(tmp_path / "overlay.avi")
    seen = {}
    real_b1, real_b7, real_b9 = M.run_b1_homography_rpca, M.run_b7_spectral_chroma, M.run_b9_lens_glint

    def b1(*a, **k):
        res = real_b1(*a, **k)
        seen["stab"], seen["rpca"] = res[4], res[2]
        seen["stab_copy"] = [np.array(res[4][i]) for i in range(len(res[4]))]  # the job closes its stores when it ends
        return res

    def b7(frames, *a, **k):
        seen["b7"] = frames
        seen["b7_copy"] = [np.array(frames[i]) for i in range(len(frames))]
        return real_b7(frames, *a, **k)

    def b9(frames, *a, **k):
        seen["b9"] = frames
        seen["b9_copy"] = [np.array(frames[i]) for i in range(len(frames))]
        return real_b9(frames, *a, **k)

    monkeypatch.setattr(M, "run_b1_homography_rpca", b1)
    monkeypatch.setattr(M, "run_b7_spectral_chroma", b7)
    monkeypatch.setattr(M, "run_b9_lens_glint", b9)
    manifest = run_job(client, clip, ["B1_HOMOGRAPHY_RPCA", "B7_SPECTRAL_CHROMA", "B9_LENS_GLINT"])

    stab = seen["stab_copy"]
    for key in ("b7_copy", "b9_copy"):
        assert len(seen[key]) == len(stab) == N
        for t in range(N):
            assert np.array_equal(seen[key][t], stab[t]), (key, t)
    assert len(seen["rpca"]) == 0  # nothing downstream wanted L, so it was not even kept
    ids = {a["id"]: a for a in manifest["artifacts"]}
    assert ids["b1_display"]["tier"] == "EXPLORATORY" and ids["b1_rpca"]["tier"] == "FORENSIC"
    assert manifest["warnings"] == []


def test_b3_b4_b5_consumers_get_the_pure_low_rank_frames(M, client, tmp_path, monkeypatch):
    clip = write_clip(tmp_path / "overlay.avi")
    seen = {}
    real_b1, real_b4 = M.run_b1_homography_rpca, M.run_b4_multiframe_sr

    def b1(*a, **k):
        res = real_b1(*a, **k)
        seen["rpca"] = res[2]
        seen["rpca_copy"] = [np.array(res[2][i]) for i in range(len(res[2]))]
        return res

    def b4(frames, *a, **k):
        seen["b4"] = [np.array(frames[i]) for i in range(len(frames))]
        return real_b4(frames, *a, **k)

    monkeypatch.setattr(M, "run_b1_homography_rpca", b1)
    monkeypatch.setattr(M, "run_b4_multiframe_sr", b4)
    manifest = run_job(client, clip, ["B1_HOMOGRAPHY_RPCA", "B4_MULTIFRAME_SR"])
    assert len(seen["b4"]) == N
    for t in range(N):
        assert np.array_equal(seen["b4"][t], seen["rpca_copy"][t])
    ids = {a["id"] for a in manifest["artifacts"]}
    assert {"b1_rpca", "b1_display", "b1_sparse", "b4_sr"} <= ids


def test_short_clip_warning_reaches_the_manifest(M, client, tmp_path):
    manifest = run_job(client, write_clip(tmp_path / "short.avi", n=5), ["B1_HOMOGRAPHY_RPCA"])
    assert len(manifest["warnings"]) == 1 and "not meaningful" in manifest["warnings"][0]


def test_rpca_ialm_reports_iterations_and_convergence(M):
    rng = np.random.default_rng(3)
    low = rng.normal(size=(60, 1)) @ rng.normal(size=(1, 10))
    info = {}
    M.rpca_ialm(low.astype(np.float32), max_iter=40, tol=1e-4, info=info)
    assert info["converged"] is True and info["final_residual"] < 1e-4 and info["iterations"] < 40
    info = {}
    M.rpca_ialm(low.astype(np.float32), max_iter=1, tol=1e-12, info=info)
    assert info["converged"] is False and info["iterations"] == 1
