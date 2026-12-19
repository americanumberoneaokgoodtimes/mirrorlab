"""B9 lens glint: scores are raw contrast and a robust z against the clip's own score map."""

import cv2
import numpy as np

W, H, N = 440, 330, 8
CX, CY = 220, 165


def noise_clip(seed=1, sigma=8.0):
    rng = np.random.default_rng(seed)
    base = rng.normal(128.0, sigma, (N, H, W, 3))
    return np.clip(base, 0, 255)


def add_lens(clip):
    """Dark annulus (radius 5..11) around a bright 3 px centre, on every frame."""
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.hypot(xx - CX, yy - CY)
    clip[:, (d >= 5) & (d <= 11), :] = 40.0
    clip[:, CY - 1:CY + 2, CX - 1:CX + 2, :] = 255.0
    return clip


def add_colour_patch(clip):
    """A saturated patch with the background's luminance: colour contrast only."""
    # BGR (0, 255, c): 0.587*255 + 0.114*0 + 0.299*c is not 128; solve for luminance 128.
    bgr = np.array([40.0, 160.0, 255.0])
    lum = 0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]
    bgr = bgr * (128.0 / lum)
    clip[:, CY - 12:CY + 13, CX - 12:CX + 13, :] = np.clip(bgr, 0, 255)
    return clip


def run(M, tmp_path, clip, rect_to_source=None):
    frames = [f.astype(np.uint8) for f in clip]
    kw = {} if rect_to_source is None else {"rect_to_source": rect_to_source}
    items = M.run_b9_lens_glint(frames, tmp_path / "b9", {}, fps=10.0, **kw)
    return items[0]["metrics"]


def test_noise_clip_has_no_candidates(M, tmp_path):
    m = run(M, tmp_path, noise_clip())
    assert m["candidate_count"] == 0, m["candidates"]
    assert m["candidates"] == []


def test_ring_with_bright_centre_is_found_once(M, tmp_path):
    m = run(M, tmp_path, add_lens(noise_clip()))
    assert m["candidate_count"] == 1, m["candidates"]
    c = m["candidates"][0]
    assert abs(c["x"] - CX) <= 4 and abs(c["y"] - CY) <= 4
    assert c["z"] >= 8 and c["score"] >= 12
    assert set(c) == {"x", "y", "radius", "score", "z", "source_xy", "texture_ratio"}


def test_source_xy_maps_back_through_the_inverse_homography(M, tmp_path):
    h_src_to_rect = np.array([[0.8, 0.1, -30.0], [-0.05, 0.9, -20.0], [1e-4, 2e-4, 1.0]])
    rect_to_source = np.linalg.inv(h_src_to_rect)
    m = run(M, tmp_path, add_lens(noise_clip()), rect_to_source)
    c = m["candidates"][0]
    p = rect_to_source @ np.array([c["x"], c["y"], 1.0])
    p = p[:2] / p[2]
    assert abs(c["source_xy"][0] - p[0]) <= 2 and abs(c["source_xy"][1] - p[1]) <= 2
    back = h_src_to_rect @ np.array([c["source_xy"][0], c["source_xy"][1], 1.0])
    back = back[:2] / back[2]
    assert abs(back[0] - CX) <= 4 and abs(back[1] - CY) <= 4


def test_saturated_colour_alone_is_not_a_candidate(M, tmp_path):
    m = run(M, tmp_path, add_colour_patch(noise_clip()))
    assert m["candidate_count"] == 0, m["candidates"]


def test_metrics_record_the_thresholds_and_radius_scale(M, tmp_path):
    m = run(M, tmp_path, noise_clip())
    assert m["thresholds"]["z_min"] == 8 and m["thresholds"]["contrast_min"] == 12
    assert m["thresholds"]["radii_scale"] == 1.0
    assert m["thresholds"]["radii"] == [6, 12, 20]


# ---- false-positive controls: structured backgrounds must not produce candidates --------------

import pytest


def block_dc(rng, sig, bs=8):
    return rng.normal(0, sig, (H // bs + 1, W // bs + 1)).repeat(bs, 0).repeat(bs, 1)[:H, :W]


def block_clip(n, sig_dc, seed):
    rng = np.random.default_rng(seed)
    return np.clip(128 + block_dc(rng, sig_dc)[None, :, :, None] + rng.normal(0, sig_dc / 2, (n, H, W, 3)), 0, 255)


def blurred_clip(n, sig, seed):
    rng = np.random.default_rng(seed)
    noise = rng.normal(0, sig, (n, H, W, 3)).astype(np.float32)
    return np.clip(128 + np.stack([cv2.GaussianBlur(f, (0, 0), 2.0) * 4 for f in noise]), 0, 255)


@pytest.mark.parametrize("n", [1, 4])
@pytest.mark.parametrize("sigma", [2, 5, 10, 20])
def test_white_noise_is_rejected_by_z_alone_and_by_contrast(M, tmp_path, n, sigma):
    for seed in (1, 2):
        m = run(M, tmp_path / f"s{seed}", np.clip(128 + np.random.default_rng(seed).normal(0, sigma, (n, H, W, 3)), 0, 255))
        assert m["candidate_count"] == 0, m["candidates"]
        assert m["peak_z"] < 8, m["peak_z"]  # z alone rejects it (measured max 6.0 at sigma 20, N=1)


@pytest.mark.parametrize("n", [1, 4])
@pytest.mark.parametrize("sigma_dc", [5, 10, 20])
def test_block_dc_structure_is_not_a_candidate(M, tmp_path, n, sigma_dc):
    for seed in (1, 2):
        m = run(M, tmp_path / f"s{seed}", block_clip(n, sigma_dc, seed))
        assert m["candidate_count"] == 0, (m["candidates"], m["peak_z"], m["peak_score"], m["texture_floor"])


@pytest.mark.parametrize("sigma", [10, 20])
def test_blurred_noise_is_not_a_candidate(M, tmp_path, sigma):
    for n in (1, 4):
        m = run(M, tmp_path / f"n{n}", blurred_clip(n, sigma, 1))
        assert m["candidate_count"] == 0, (m["candidates"], m["peak_z"], m["peak_score"], m["texture_floor"])


@pytest.mark.parametrize("n", [1, 4])
def test_true_lens_is_still_found_on_moderate_block_texture(M, tmp_path, n):
    m = run(M, tmp_path, add_lens(block_clip(n, 5, 1)))
    assert m["candidate_count"] == 1, m["candidates"]
    c = m["candidates"][0]
    assert abs(c["x"] - CX) <= 4 and abs(c["y"] - CY) <= 4
    assert c["score"] >= 3 * m["texture_floor"]


def test_thresholds_document_the_texture_gate_and_units(M, tmp_path):
    m = run(M, tmp_path, noise_clip())
    assert m["thresholds"]["texture_ratio"] == 3 and m["thresholds"]["texture_pct"] == 99
    assert "symmetry-weighted" in m["score_units"]
    assert "decoded-frame" in m["source_xy_mapping"] or m["source_xy_mapping"] == "unavailable"


def parity_clip():
    """Deterministic coloured, textured clip from an integer formula (no RNG, no rounding);
    helpers/b9_dump.mjs builds the same pixels from the same formula."""
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.hypot(xx - 220, yy - 165)
    frames = []
    for t in range(2):
        r = 90 + ((xx * 3 + yy * 5 + 7 * t) % 23) * 2
        g = 120 + ((xx * 4 + yy * 7 + 3 * t) % 19) * 2
        b = 60 + ((xx * 5 + yy * 3 + 5 * t) % 29) * 2
        f = np.stack([b, g, r], axis=-1).astype(np.float64)  # BGR
        f[(d >= 5) & (d <= 11)] = 40
        f[164:167, 219:222] = 255
        frames.append(f)
    return np.stack(frames)


def test_python_and_browser_engines_agree_on_the_same_clip(M, tmp_path):
    import json
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    helper = Path(__file__).parent / "helpers" / "b9_dump.mjs"
    out = subprocess.run([node, str(helper)], capture_output=True, text=True, timeout=600, check=True).stdout
    js = json.loads(out)
    py = run(M, tmp_path, parity_clip())
    assert py["candidate_count"] == len(js["candidates"]) == 1
    a, b = py["candidates"][0], js["candidates"][0]
    assert abs(a["x"] - b["x"]) <= 1 and abs(a["y"] - b["y"]) <= 1
    assert a["score"] == pytest.approx(b["score"], rel=0.05)
    assert a["z"] == pytest.approx(b["z"], rel=0.05)
    assert py["thresholds"]["radii"] == js["thresholds"]["radii"]
    assert py["texture_rejected_count"] == len(js["textureRejected"])
    assert a["texture_ratio"] == pytest.approx(b["texture_ratio"], rel=0.05)


# ---- several lenses, larger lenses, small clips: the texture floor must not reject real lenses --

def draw_lens(clip, cx, cy, ring=(5, 11), disc=None):
    h, w = clip.shape[1:3]
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.hypot(xx - cx, yy - cy)
    sel = (d <= disc) if disc is not None else ((d >= ring[0]) & (d <= ring[1]))
    clip[:, sel, :] = 40.0
    clip[:, cy - 1:cy + 2, cx - 1:cx + 2, :] = 255.0
    return clip


LENS_SITES = [(70, 60), (370, 70), (220, 165), (80, 270), (360, 265)]


@pytest.mark.parametrize("count", [2, 3, 4, 5])
def test_several_lenses_on_one_clip_are_all_found(M, tmp_path, count):
    clip = np.clip(128 + np.random.default_rng(3).normal(0, 8, (4, H, W, 3)), 0, 255)
    for cx, cy in LENS_SITES[:count]:
        draw_lens(clip, cx, cy)
    m = run(M, tmp_path, clip)
    assert m["candidate_count"] == count, (m["candidates"], m["texture_rejected"], m["texture_floor"])
    for cx, cy in LENS_SITES[:count]:
        assert any(abs(c["x"] - cx) <= 4 and abs(c["y"] - cy) <= 4 for c in m["candidates"]), (cx, cy)


def test_large_solid_disc_is_found(M, tmp_path):
    clip = np.clip(128 + np.random.default_rng(3).normal(0, 8, (4, H, W, 3)), 0, 255)
    draw_lens(clip, CX, CY, disc=30)
    m = run(M, tmp_path, clip)
    assert m["candidate_count"] == 1, (m["candidates"], m["texture_rejected"], m["texture_floor"])
    assert abs(m["candidates"][0]["x"] - CX) <= 4 and abs(m["candidates"][0]["y"] - CY) <= 4


def test_large_hollow_ring_is_reported_on_its_arcs(M, tmp_path):
    """KNOWN LIMIT: a hollow ring (R24) is wider than the largest search scale, so its dark arcs register
    as small cavities instead of one lens at the centre. Detected and not texture-rejected, but not one hit."""
    clip = np.clip(128 + np.random.default_rng(3).normal(0, 8, (4, H, W, 3)), 0, 255)
    draw_lens(clip, CX, CY, ring=(18, 24))
    m = run(M, tmp_path, clip)
    assert m["candidate_count"] >= 1 and m["texture_rejected_count"] == 0
    for c in m["candidates"]:
        assert 12 <= np.hypot(c["x"] - CX, c["y"] - CY) <= 30, c


def test_small_clip_finds_a_standard_lens(M, tmp_path):
    """120x90: the search radii scale with width/440, so a lens of the usual pixel size is a large target."""
    rng = np.random.default_rng(3)
    clip = np.clip(128 + rng.normal(0, 8, (4, 90, 120, 3)), 0, 255)
    draw_lens(clip, 60, 45)
    m = run(M, tmp_path, clip)
    assert m["candidate_count"] == 1, (m["candidates"], m["texture_rejected"], m["texture_floor"], m["thresholds"])
    assert abs(m["candidates"][0]["x"] - 60) <= 4 and abs(m["candidates"][0]["y"] - 45) <= 4


def test_texture_rejection_is_disclosed_in_the_metrics(M, tmp_path):
    m = run(M, tmp_path, add_lens(block_clip(4, 10, 1)))
    assert m["candidate_count"] == 0
    assert m["texture_rejected_count"] > 0 and len(m["texture_rejected"]) == m["texture_rejected_count"]
    assert m["texture_rejected"][0]["texture_ratio"] < 6 and m["texture_rejected"][0]["reason"]
    assert "does not prove" in m["limits"] and "suppressed" in m["limits"]


def many_lens_clip(count):
    rng = np.random.default_rng(3)
    clip = np.clip(128 + rng.normal(0, 8, (4, 660, 880, 3)), 0, 255)
    xs = [80 + 160 * i for i in range(5)]
    ys = [80, 330, 580]
    sites = [(x, y) for y in ys for x in xs][:count]
    for cx, cy in sites:
        draw_lens(clip, cx, cy)
    return clip, sites


@pytest.mark.parametrize("count", [9, 12])
def test_more_lenses_than_the_report_cap_do_not_poison_the_floor(M, tmp_path, count):
    """880x660 doubles every search radius; 9 and 12 lenses exceed the report cap of 8."""
    clip, sites = many_lens_clip(count)
    m = run(M, tmp_path, clip)
    assert m["significant_peaks"] == count
    assert m["texture_rejected_count"] == 0, m["texture_rejected"]
    assert m["candidate_count"] == 8 and m["cap_reached"] and m["candidates_omitted"] == count - 8
    for c in m["candidates"]:
        assert any(abs(c["x"] - cx) <= 8 and abs(c["y"] - cy) <= 8 for cx, cy in sites)
    assert m["texture_floor"] < 12


def test_limits_state_arc_hits_and_the_report_cap(M, tmp_path):
    m = run(M, tmp_path, noise_clip())
    assert "several arc hits" in m["limits"] and "not a lens count" in m["limits"]
    assert "At most 8 candidates" in m["limits"]
    assert m["cap_reached"] is False and m["candidates_omitted"] == 0


def test_cavity_not_masked_by_larger_colour_halo(M, tmp_path):
    """T1.3: colour at a larger radius must not replace the luminance contrast of a real dark cavity."""
    clip = noise_clip(sigma=2.0)
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.hypot(xx - CX, yy - CY)
    bgr = np.array([40.0, 160.0, 255.0])
    bgr = bgr * (128.0 / (0.114 * bgr[0] + 0.587 * bgr[1] + 0.299 * bgr[2]))
    clip[:, (d > 14) & (d <= 26), :] = np.clip(bgr, 0, 255)  # colourful, luminance-neutral halo
    clip[:, d <= 6, :] = 100.0  # dark cavity
    m = run(M, tmp_path, clip)
    assert m["candidate_count"] >= 1, m
    c = m["candidates"][0]
    assert abs(c["x"] - CX) <= 4 and abs(c["y"] - CY) <= 4
