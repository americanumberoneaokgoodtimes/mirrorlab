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
    assert set(c) == {"x", "y", "radius", "score", "z", "source_xy"}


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
