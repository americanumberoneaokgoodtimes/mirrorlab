"""T6.2: B12 near-IR / channel isolation (Python engine) and its shared fixture with the browser engine."""
import numpy as np
import pytest

from conftest import run_job, write_video

FIX_W, FIX_H, FIX_N = 5, 4, 6


def fixture_rgb():
    t, y, x, c = np.meshgrid(range(FIX_N), range(FIX_H), range(FIX_W), range(3), indexing="ij")
    return ((t * 41 + y * 17 + x * 9 + c * 23 + (t * y * 7) % 31 + ((x + 1) * (y + 2) * (c + 1) * 37) % 53) % 256).astype(np.uint8)  # (N, H, W, 3) RGB


def fixture_bgr(M):
    return [np.ascontiguousarray(f[:, :, ::-1]) for f in fixture_rgb()]


def test_magenta_excess_is_r_plus_b_over_two_minus_g(M):
    f = np.zeros((2, 2, 3), np.uint8)  # BGR
    f[0, 0] = (200, 100, 200)  # R=200 G=100 B=200: excess +100
    f[0, 1] = (0, 255, 0)  # pure green: -255
    f[1, 0] = (50, 50, 50)  # grey: 0
    f[1, 1] = (255, 0, 0)  # pure blue: +127.5
    img, mean_e = M._b12_frame(f, "ir_magenta", 1.0)
    g = img[:, :, 0]
    assert g[0, 0] == 228 and g[0, 1] == 0 and g[1, 0] == 128 and g[1, 1] == 255  # 128 + e, half rounds up, clipped
    assert mean_e == pytest.approx((100 - 255 + 0 + 127.5) / 4)
    assert (img[:, :, 0] == img[:, :, 1]).all() and (img[:, :, 1] == img[:, :, 2]).all()


def test_planes_and_chroma(M):
    f = np.zeros((1, 3, 3), np.uint8)
    f[0, 0] = (10, 20, 30)  # B G R
    f[0, 1] = (255, 255, 255)
    f[0, 2] = (0, 0, 255)  # pure red: Cr is high, Cb is low
    assert [int(M._b12_frame(f, v, 1.0)[0][0, 0, 0]) for v in "rgb"] == [30, 20, 10]
    cr = M._b12_frame(f, "cr", 1.0)[0][0, :, 0]
    cb = M._b12_frame(f, "cb", 1.0)[0][0, :, 0]
    assert cr[1] == 128 and cb[1] == 128, "white is neutral chroma"
    assert cr[2] > 250 and cb[2] < 100  # Cb of pure red = 128 - 0.1687 * 255 = 85


def test_pulsing_region_lights_up_the_flicker_map_and_static_one_does_not(M, tmp_path):
    rng = np.random.default_rng(2)
    base = rng.integers(90, 100, (16, 24, 3), dtype=np.uint8)
    frames = []
    for t in range(10):
        f = base.copy()
        if t % 2 == 0:
            f[4:10, 4:10, 2] = 230  # red channel pulses (B and G fixed) -> magenta-excess pulse
            f[4:10, 4:10, 0] = 230
        f[12:16, 16:24, 2] = 230  # constant magenta patch: strong excess but no flicker
        f[12:16, 16:24, 0] = 230
        frames.append(f)
    res = M.run_b12_ir_channel(frames, tmp_path, {"b12_view": "flicker", "b12_boost": 3})
    assert len(res) == 1 and res[0]["id"] == "b12_ir_channel" and "video_path" not in res[0]
    img = M.cv2.imread(str(res[0]["path"]))
    pulse, steady = img[5:9, 5:9].mean(), img[13:15, 17:23].mean()
    assert pulse > 200 and steady < 60, (pulse, steady)
    m = res[0]["metrics"]
    assert m["view"] == "flicker" and m["max_pixel_flicker_std"] > 50 and "not proof" in m["note"]
    # The per-frame series carries the pulse too: even and odd frames differ.
    pf = m["per_frame_mean_excess"]
    assert len(pf) == 10 and pf[0] > pf[1] and m["excess_std_across_frames"] > 0


def test_options_are_clamped_and_unknowns_fall_back(M, tmp_path):
    frames = [np.full((8, 8, 3), 60 + t, np.uint8) for t in range(3)]
    for given, want in ((0, 1.0), (50, 8.0), ("x", 3.0), (None, 3.0)):
        assert M.run_b12_ir_channel(frames, tmp_path, {"b12_boost": given})[0]["metrics"]["boost"] == want
    assert M.run_b12_ir_channel(frames, tmp_path, {"b12_view": "bogus"})[0]["metrics"]["view"] == "ir_magenta"
    assert M.run_b12_ir_channel(frames[:1], tmp_path, {"b12_view": "flicker"}) == []
    assert M.run_b12_ir_channel([], tmp_path, {}) == []


def test_job_runs_b12_with_a_video_and_seals_it(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    m = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B12_IR_CHANNEL_ISO"], params={"b12_view": "cr"})
    art = next(a for a in m["artifacts"] if a["branch"] == "B12_IR_CHANNEL_ISO")
    assert art["metrics"]["view"] == "cr" and art["metrics"]["engine"] == "python"
    assert art.get("video_rel_path") and art["video_sha256"] and art["sha256"]


def test_fixture_expected_values_for_the_browser_test(M, tmp_path):
    # Pasted into tests/js/b12_ir_channel.test.mjs; if a formula changes both must change.
    bgr = fixture_bgr(M)
    got = {}
    for view in ("ir_magenta", "cr", "cb"):
        img, _ = M._b12_frame(bgr[2], view, 3.0)
        got[view] = [int(v) for v in img[:, :, 0].flatten()[:10]]
    assert got == EXPECTED_VIEWS
    flick = M.run_b12_ir_channel(bgr, tmp_path / "b12fix", {"b12_view": "flicker", "b12_boost": 3.0})[0]
    img = M.cv2.imread(str(flick["path"]))[:, :, ::-1]  # RGB
    assert int(img.sum()) == EXPECTED_FLICKER_SUM


EXPECTED_VIEWS = {
    "ir_magenta": [49, 128, 128, 208, 128, 128, 128, 128, 49, 49],
    "cr": [64, 107, 70, 113, 90, 79, 70, 62, 66, 57],
    "cb": [137, 152, 194, 210, 172, 184, 194, 204, 135, 145],
}
EXPECTED_FLICKER_SUM = 11475
