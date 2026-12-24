"""T3.9: the mirror quad is found on a dark, low-contrast bezel (the fixed Canny thresholds missed it)."""

import cv2
import numpy as np

W, H = 320, 240
TRUTH = (60, 40, 260, 200)  # x0, y0, x1, y1 of the bezel's outer edge


def _dark_mirror(wall=14, bezel=30, glass=9, noise=1.0, seed=3):
    rng = np.random.default_rng(seed)
    g = np.full((H, W), wall, np.float32)
    x0, y0, x1, y1 = TRUTH
    g[y0:y1, x0:x1] = bezel
    g[y0 + 6:y1 - 6, x0 + 6:x1 - 6] = glass
    g += rng.normal(0, noise, g.shape)
    g = np.clip(g, 0, 255).astype(np.uint8)
    return cv2.merge([g, g, g])


def _iou(quad):
    a = np.zeros((H, W), np.uint8)
    b = np.zeros((H, W), np.uint8)
    cv2.fillPoly(a, [np.array(quad, np.int32)], 1)
    x0, y0, x1, y1 = TRUTH
    b[y0:y1, x0:x1] = 1
    return float((a & b).sum()) / float((a | b).sum())


def test_dark_low_contrast_bezel_is_found(M):
    info = {}
    quad = M.detect_mirror_quad(_dark_mirror(), info)
    assert info["found"] is True, info
    assert _iou(quad) > 0.9, (quad, _iou(quad))


def test_the_old_fixed_thresholds_missed_it(M):
    gray = cv2.cvtColor(_dark_mirror(), cv2.COLOR_BGR2GRAY)
    assert cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 140).sum() == 0


def test_adaptive_thresholds_follow_the_scene(M):
    lo_d, hi_d = M.canny_thresholds(np.full((10, 10), 20, np.uint8))
    lo_b, hi_b = M.canny_thresholds(np.full((10, 10), 150, np.uint8))
    assert (lo_d, hi_d) == (15, 27)
    assert lo_b == 99 and hi_b == 200
    assert hi_d - lo_d >= 10


def test_bright_mirror_still_found_and_blank_frame_falls_back(M):
    bright = _dark_mirror(wall=90, bezel=200, glass=60)
    info = {}
    assert _iou(M.detect_mirror_quad(bright, info)) > 0.9 and info["found"]
    blank = np.full((H, W, 3), 40, np.uint8)
    info = {}
    quad = M.detect_mirror_quad(blank, info)
    assert info["found"] is False
    assert quad[0] == [int(W * 0.08), int(H * 0.08)]


def _analyze(client, tmp_path, frame, name):
    path = tmp_path / name
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (W, H))
    for _ in range(8):
        vw.write(frame)
    vw.release()
    with path.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": (name, fh, "application/octet-stream")})
    assert res.status_code == 200, res.text
    return res.json()["analysis"]


def test_analysis_says_whether_the_roi_was_found_or_is_the_default_inset(M, client, tmp_path):
    found = _analyze(client, tmp_path, _dark_mirror(), "mirror.avi")
    assert found["roi_source"] == "detected"
    flat = _analyze(client, tmp_path, np.full((H, W, 3), 90, np.uint8), "flat.avi")
    assert flat["roi_source"] == "default_inset"  # nothing to find: the page must not call this a detection
    assert flat["roi_quad"][0] == [int(W * 0.08), int(H * 0.08)]
