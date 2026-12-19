"""T6.1: B11 low-percentile dark envelope (Python engine) and its shared fixture with the browser engine."""
import numpy as np
import pytest

from conftest import run_job, write_video

# Shared with tests/js/b11_envelope.test.mjs: the same formula builds the frames in both engines.
FIX_W, FIX_H, FIX_N = 5, 4, 9


def fixture_frames_rgb():
    t, y, x, c = np.meshgrid(range(FIX_N), range(FIX_H), range(FIX_W), range(3), indexing="ij")
    return ((t * 37 + y * 11 + x * 7 + c * 5 + (t * x * 13) % 29) % 256).astype(np.uint8)  # (N, H, W, 3) RGB


def test_rank_is_nearest_rank_with_half_rounding_up(M):
    assert [M.b11_rank(9, p) for p in (2, 10, 30)] == [0, 1, 2]  # 0.16 -> 0, 0.8 -> 1, 2.4 -> 2
    assert M.b11_rank(11, 15) == 2  # 1.5 rounds up
    assert M.b11_rank(2, 30) == 0 and M.b11_rank(1, 10) == 0
    assert M.b11_rank(500, 30) == 150  # floor(0.3*499 + 0.5) = 150


def test_percentile_selects_the_exact_element(M):
    rgb = fixture_frames_rgb()
    bgr = [np.ascontiguousarray(f[:, :, ::-1]) for f in rgb]
    for pct in (2, 10, 30):
        env = M._temporal_percentile_banded(bgr, pct)
        k = M.b11_rank(FIX_N, pct)
        want = np.sort(np.stack(bgr), axis=0)[k]
        assert env.dtype == np.uint8 and (env == want).all()


def test_glare_that_moves_away_is_removed_and_static_glare_is_not(M, tmp_path):
    rng = np.random.default_rng(1)
    base = rng.integers(60, 90, (24, 32, 3), dtype=np.uint8)
    frames = []
    for t in range(12):
        f = base.copy()
        f[:, 2 * t:2 * t + 3] = 250  # a bright bar sweeping across: each column is lit in 3 of 12 frames
        f[0:4, 0:4] = 250  # glare that never leaves
        frames.append(f)
    res = M.run_b11_dark_envelope(frames, tmp_path, {"b11_percentile": 10})
    assert len(res) == 1 and res[0]["branch"] == "B11_DARK_ENVELOPE" and res[0]["tier"] == "FORENSIC"
    env = M.cv2.imread(str(res[0]["path"]))
    assert env[10:20, 6:30].max() < 100, "the sweeping bar is gone"
    assert env[0:4, 0:4].min() == 250, "glare present in every frame cannot be removed"
    m = res[0]["metrics"]
    assert m["percentile"] == 10 and m["frames"] == 12 and m["mean_level_drop"] > 0 and "NOT removed" in m["method_note"]


def test_percentile_is_clamped_and_bad_values_fall_back(M, tmp_path):
    frames = [np.full((8, 8, 3), v, np.uint8) for v in range(6)]
    for given, want in ((0, 2.0), (99, 30.0), ("x", 10.0), (float("nan"), 10.0), (None, 10.0)):
        got = M.run_b11_dark_envelope(frames, tmp_path, {"b11_percentile": given})[0]["metrics"]["percentile"]
        assert got == want, (given, got)
    assert M.run_b11_dark_envelope(frames[:1], tmp_path, {}) == []


def test_job_runs_b11_and_seals_it(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    m = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B11_DARK_ENVELOPE"], params={"b11_percentile": 20})
    art = next(a for a in m["artifacts"] if a["branch"] == "B11_DARK_ENVELOPE")
    assert art["metrics"]["percentile"] == 20 and art["metrics"]["engine"] == "python"
    assert "nearest-rank" in art["metrics"]["method"]
    assert art["sha256"] and art["rel_path"].endswith("dark_envelope_p20.png")


def test_unknown_branch_names_are_still_refused(client):
    res = client.post("/api/run", json={"run_id": "abcd1234", "roi_quad": [[0, 0], [1, 0], [1, 1], [0, 1]], "branches": ["B99_NOPE"]})
    assert res.status_code in (400, 404, 422)


def test_fixture_expected_values_for_the_browser_test(M):
    # These literals are pasted into tests/js/b11_envelope.test.mjs; if the rule changes, both must change.
    bgr = [np.ascontiguousarray(f[:, :, ::-1]) for f in fixture_frames_rgb()]
    env = M._temporal_percentile_banded(bgr, 10)[:, :, ::-1]  # back to RGB
    assert int(env.sum()) == EXPECTED_SUM and env.flatten()[:12].tolist() == EXPECTED_HEAD


EXPECTED_SUM = 1994
EXPECTED_HEAD = [3, 8, 13, 14, 19, 17, 25, 30, 24, 36, 41, 46]
