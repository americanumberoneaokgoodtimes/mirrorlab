"""T5.3: B6 can audit a chosen branch and reports per-frame SSIM / PSNR / edge recall next to the unverified fraction."""
import pytest

from conftest import run_job, write_video


def _b6(manifest):
    return next(a for a in manifest["artifacts"] if a["branch"] == "B6_UNCERTAINTY_MAP")


def test_similarity_numbers_are_sane(M):
    np, cv2 = M.np, M.cv2
    rng = np.random.default_rng(3)
    ref = cv2.GaussianBlur(rng.integers(0, 255, (96, 128, 3), dtype=np.uint8), (0, 0), 1.2)
    ref[20:70, 30:90] = 200
    ssim, psnr = M._block_ssim_psnr(ref, ref)
    assert ssim == pytest.approx(1.0) and psnr == 100.0
    blurred = cv2.GaussianBlur(ref, (0, 0), 4.0)
    ssim_b, psnr_b = M._block_ssim_psnr(ref, blurred)
    assert 0.0 < ssim_b < 0.98 and 15 < psnr_b < 60
    noisy = np.clip(ref.astype(int) + rng.integers(-40, 40, ref.shape), 0, 255).astype(np.uint8)
    assert M._block_ssim_psnr(ref, noisy)[0] < ssim_b + 0.5
    _, _, same = M._coherence_frame_ex(ref, ref)
    _, _, soft = M._coherence_frame_ex(ref, blurred)
    assert same["edge_recall"] == 1.0
    assert soft["edge_recall"] < same["edge_recall"] and soft["ssim"] < same["ssim"]


def test_ratio_is_unchanged_by_the_extended_function(M):
    np = M.np
    rng = np.random.default_rng(5)
    a = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    b = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    img1, r1 = M._coherence_frame(a, b)
    img2, r2, _ = M._coherence_frame_ex(a, b)
    assert r1 == r2 and (img1 == img2).all()


def test_job_reports_per_frame_series_and_the_chosen_candidate(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=10, fps=15)
    m = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B4_MULTIFRAME_SR", "B6_UNCERTAINTY_MAP"], params={"b6_candidate": "b4"})
    b6 = _b6(m)["metrics"]
    assert b6["candidate"] == "B4_SR" and b6["candidate_requested"] == "b4" and b6["candidate_fallback"] is False
    pf = b6["per_frame"]
    n = len(pf["unverified_edge_fraction"])
    assert n >= 2 and all(len(pf[k]) == n for k in ("ssim", "psnr_db", "edge_recall"))
    assert all(0.0 <= v <= 1.0 for v in pf["ssim"] + pf["edge_recall"])
    assert pf["unverified_edge_fraction"] == m["metrics"]["per_frame_unverified_edge_fraction"]


def test_default_prefers_the_last_enhancement_and_an_explicit_choice_overrides_it(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    both = ["B1_HOMOGRAPHY_RPCA", "B3_RETINEXFORMER", "B4_MULTIFRAME_SR", "B6_UNCERTAINTY_MAP"]
    auto = _b6(run_job(client, video, both))["metrics"]
    assert auto["candidate"] == "B3_Retinex" and auto["candidate_requested"] == "auto"
    rpca = _b6(run_job(client, video, both, params={"b6_candidate": "b1_rpca"}))["metrics"]
    assert rpca["candidate"] == "B1_RPCA_vs_Raw" and rpca["candidate_fallback"] is False
    four = _b6(run_job(client, video, both, params={"b6_candidate": "b4"}))["metrics"]
    assert four["candidate"] == "B4_SR"


def test_a_missing_choice_falls_back_and_says_so(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    m = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B6_UNCERTAINTY_MAP"], params={"b6_candidate": "b3"})
    b6 = _b6(m)["metrics"]
    assert b6["candidate_fallback"] is True and b6["candidate"] == "B1_RPCA_vs_Raw"
    assert any("B6 was asked to audit B3_Retinex" in w for w in m["warnings"])
