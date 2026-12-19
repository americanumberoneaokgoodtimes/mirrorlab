"""T6.5: two-plane motion segmentation of a flow field (Python engine)."""
import numpy as np
import pytest

from conftest import run_job, write_video

W, H = 320, 240


def two_plane_flow(noise=0.05, seed=3):
    """Left 55%: nearly static plane. Right 45%: a different homography (shift + small expansion)."""
    rng = np.random.default_rng(seed)
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float64)
    flow = np.zeros((H, W, 2), np.float32)
    left = xs < 0.55 * W
    flow[..., 0] = np.where(left, 0.1, 4.0 + 0.01 * (xs - 200))
    flow[..., 1] = np.where(left, -0.05, 1.5 + 0.004 * (ys - 120))
    flow += rng.normal(0, noise, flow.shape).astype(np.float32)
    return flow, left


def test_rng_matches_the_browser_generator(M):
    # First outputs of mulberry32(12345); the same literals are asserted in tests/js/b2_planes.test.mjs.
    r = M._Mulberry32(12345)
    assert [round(r.next(), 9) for _ in range(3)] == EXPECTED_RNG


def test_homography_is_recovered_exactly_from_four_points(M):
    H0 = np.array([[1.02, 0.01, 3.0], [-0.01, 0.99, -2.0], [1e-5, 2e-5, 1.0]])
    P = np.array([[10.0, 20.0], [300.0, 30.0], [290.0, 200.0], [15.0, 210.0]])
    x, y = M._plane_apply(H0, P[:, 0], P[:, 1])
    H = M._plane_h_from_points(P, np.stack([x, y], axis=1))
    q = np.array([[100.0, 100.0], [50.0, 180.0]])
    a = M._plane_apply(H0, q[:, 0], q[:, 1])
    b = M._plane_apply(H, q[:, 0], q[:, 1])
    assert np.allclose(a[0], b[0], atol=1e-6) and np.allclose(a[1], b[1], atol=1e-6)


def test_two_planes_are_found_and_pixels_are_assigned_to_the_right_one(M):
    flow, left = two_plane_flow()
    seg = M.segment_planes(flow, 1.0, 1001)
    assert seg["two_planes"] and seg["separation_px"] > 2.0
    assert 0.40 < seg["frac1"] < 0.75 and 0.20 < seg["frac2"] < 0.55 and seg["frac1"] + seg["frac2"] > 0.9
    p1, p2 = seg["p1"], seg["p2"]
    d = seg["step"]
    left_g = (seg["xs"][None, :] * np.ones_like(p1) < 0.55 * W - 4)
    dominant = p1 > 0.5
    other = p2 > 0.5
    plane1_is_left = (dominant & left_g).sum() > (dominant & ~left_g).sum()
    a, b = (dominant, other) if plane1_is_left else (other, dominant)  # a = plane that should cover the left part
    assert (a & left_g).sum() / left_g.sum() > 0.95
    assert (b & ~left_g).sum() / (~left_g).sum() > 0.95
    assert (a & ~left_g).sum() / (~left_g).sum() < 0.05


def test_a_single_plane_is_not_split(M):
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float64)
    flow = np.stack([2.0 + 0.004 * xs, -1.0 + 0.002 * ys], axis=-1).astype(np.float32)
    flow += np.random.default_rng(1).normal(0, 0.05, flow.shape).astype(np.float32)
    seg = M.segment_planes(flow, 1.0, 5)
    assert not seg["two_planes"] and seg["frac2"] == 0.0 and seg["frac1"] > 0.95
    assert float(seg["p2"].max()) == 0.0


def test_garbage_flow_yields_no_confident_plane(M):
    rng = np.random.default_rng(9)
    flow = rng.normal(0, 8.0, (H, W, 2)).astype(np.float32)
    seg = M.segment_planes(flow, 1.0, 7)
    assert not seg["two_planes"]
    assert seg["frac1"] < 0.3


def test_tiny_frames_do_not_crash(M):
    seg = M.segment_planes(np.zeros((9, 9, 2), np.float32), 1.0, 1)
    assert seg["points"] == 0 and not seg["two_planes"]
    frame = M._plane_frame(seg, 9, 9)
    assert frame.shape == (9, 9, 3) and frame.max() == 0


def test_frame_colours_are_plane_probabilities(M):
    flow, _ = two_plane_flow(noise=0.02)
    seg = M.segment_planes(flow, 1.0, 11)
    img = M._plane_frame(seg, W, H)
    assert img.shape == (H, W, 3) and img[:, :, 1].max() == 0
    assert img[:, :, 0].max() > 200 and img[:, :, 2].max() > 200


def test_job_writes_the_mask_video_and_statistics(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    m = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B2_OPTICAL_FLOW"], params={"b2_planes": True, "b2_plane_thresh": 1.5})
    arts = {a["id"]: a for a in m["artifacts"]}
    assert "b2_flow" in arts and "b2_planes" in arts
    pl = arts["b2_planes"]
    assert pl["metrics"]["threshold_px"] == 1.5 and pl["metrics"]["pairs"] == 7
    assert len(pl["metrics"]["per_pair"]["separation_px"]) == 7
    assert pl.get("video_rel_path") and pl["video_sha256"] and pl["sha256"]
    assert "Which plane is the glass is for the examiner" in pl["metrics"]["method_note"]


def test_default_job_has_no_plane_artifact(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=6, fps=15)
    m = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B2_OPTICAL_FLOW"])
    assert {a["id"] for a in m["artifacts"] if a["branch"] == "B2_OPTICAL_FLOW"} == {"b2_flow"}


EXPECTED_RNG = [0.979728268, 0.306752264, 0.484205422]
