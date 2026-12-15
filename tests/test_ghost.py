"""Task 18: ghost detection (estimate_ghost) and B8 deconvolution, with the fixtures of ghost_fixture.py.

The audit's findings these tests pin: blurred and textured scenes without a ghost "detected" one at 4 px,
real ghosts were missed on blurred scenes, the sign of the offset was lost ((-12, 6) came back (12, -6)),
and B8 auto mode applied a filter and reported auto_detected true with no evidence."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

import ghost_fixture as gf
from conftest import run_job, write_video

def est(M, name, **kw):
    details = {}
    ghosts, blur = gf.CASES[name]
    return M.estimate_ghost(gf.clip_bgr(ghosts, blur), details=details, **kw), details


@pytest.mark.parametrize("name,offset", [("ghost_12_6", (12, 6)), ("ghost_m12_6", (-12, 6)), ("ghost_18_0", (18, 0))])
def test_textured_ghost_returns_the_exact_signed_offset(M, name, offset):
    r, _ = est(M, name)
    assert r is not None
    assert (r["dx"], r["dy"]) == offset
    assert r["direction_ambiguous"] is False
    assert 0.0 < r["confidence"] < 1.0


@pytest.mark.parametrize("name", ["plain", "blur2_plain", "blur3_plain"])
def test_textured_and_blurred_scenes_without_a_ghost_give_none(M, name):
    r, details = est(M, name)
    assert r is None, r
    assert details["reason"] in ("no_peak", "no_local_maximum", "ambiguous_weak")


@pytest.mark.parametrize("name", ["blur2_ghost_12_6", "blur3_ghost_12_6"])
def test_blurred_scene_with_a_real_ghost_is_detected(M, name):
    # binomial blur of 2 and 3 passes (sigma 1.41 and 1.73 px), ghost weight 0.35
    r, _ = est(M, name)
    assert r is not None
    assert (r["dx"], r["dy"]) == (12, 6)
    assert r["direction_ambiguous"] is False


def test_symmetric_double_ghost_is_direction_ambiguous(M):
    r, _ = est(M, "double_10_5")
    assert r is not None
    assert r["direction_ambiguous"] is True
    assert {(c["dx"], c["dy"]) for c in r["candidates"]} == {(10, 5), (-10, -5)}


def test_single_frame_and_frame_list_are_both_accepted(M):
    frames = gf.clip_bgr(*gf.CASES["ghost_m12_6"])
    one = M.estimate_ghost(frames[3])
    many = M.estimate_ghost(frames)
    assert (one["dx"], one["dy"]) == (many["dx"], many["dy"]) == (-12, 6)
    assert one["frames_used"] == 1 and many["frames_used"] == 8
    gray = M.estimate_ghost(gf.clip_gray(*gf.CASES["ghost_m12_6"]))
    assert (gray["dx"], gray["dy"]) == (-12, 6)


def test_flat_and_tiny_frames_are_none_with_a_reason(M):
    d = {}
    assert M.estimate_ghost([np.full((120, 160, 3), 90, np.uint8)] * 4, details=d) is None
    assert d["reason"] == "flat_frames"
    assert M.estimate_ghost([np.zeros((30, 30, 3), np.uint8)], details=d) is None
    assert d["reason"] == "frame_too_small"


def test_mask_restricts_the_analysed_region(M):
    frames = gf.clip_bgr(*gf.CASES["ghost_12_6"])
    mask = np.zeros(frames[0].shape[:2], bool)
    mask[20:220, 20:300] = True
    r = M.estimate_ghost(frames, mask=mask)
    assert r is not None and (r["dx"], r["dy"]) == (12, 6)
    tiny = np.zeros_like(mask)
    tiny[:10, :10] = True
    d = {}
    assert M.estimate_ghost(frames, mask=tiny, details=d) is None
    assert d["reason"] == "mask_too_small"


# ---- pre-analysis ---------------------------------------------------------------------------------

def test_pre_analysis_uses_the_same_estimator_in_2d(M):
    frames = gf.clip_gray(*gf.CASES["ghost_m12_6"])
    g = M.compute_ghosting_metrics(np.repeat(frames[0][:, :, None], 3, axis=2), frames)
    assert g["detected"] is True and (g["dx"], g["dy"]) == (-12, 6)
    assert g["direction_ambiguous"] is False and g["confidence"] > 0.5
    plain = gf.clip_gray(*gf.CASES["blur2_plain"])
    g = M.compute_ghosting_metrics(np.repeat(plain[0][:, :, None], 3, axis=2), plain)
    assert g["detected"] is False and g["dx"] is None and g["reason"]


# ---- B8 -------------------------------------------------------------------------------------------

def run_b8(M, tmp_path, name, params=None):
    ghosts, blur = gf.CASES[name]
    skips, logs = [], []
    items = M.run_b8_ghost_deconv(
        gf.clip_bgr(ghosts, blur), tmp_path / "b8", params or {}, fps=10.0, skips=skips, log=logs.append
    )
    return items, skips, logs


def test_b8_automatic_applies_the_signed_offset_and_records_evidence(M, tmp_path):
    items, skips, _ = run_b8(M, tmp_path, "ghost_m12_6")
    assert skips == [] and len(items) == 1
    m = items[0]["metrics"]
    assert (m["dx"], m["dy"]) == (-12, 6)
    assert m["source"] == "automatic" and m["auto_detected"] is True
    assert 0.0 < m["confidence"] < 1.0 and m["direction_ambiguous"] is False
    # measured: the filter lowers levels by roughly a / (1 + a) = 0.18 at the default a = 0.22
    assert -0.25 < m["mean_level_change"] < -0.10


@pytest.mark.parametrize("name", ["plain", "blur2_plain"])
def test_b8_without_evidence_writes_nothing_and_says_why(M, tmp_path, name):
    items, skips, logs = run_b8(M, tmp_path, name)
    assert items == []
    assert not (tmp_path / "b8" / "ghost_deconvolved.mp4").exists()
    assert len(skips) == 1
    s = skips[0]
    assert s["branch"] == "B8_GHOST_DECONV" and s["auto_detected"] is False and s["source"] == "automatic"
    assert s["reason"] and s["reason_text"]
    assert any("no output" in line for line in logs)


def test_b8_ambiguous_direction_writes_nothing_and_reports_both_candidates(M, tmp_path):
    items, skips, logs = run_b8(M, tmp_path, "double_10_5")
    assert items == []
    assert skips[0]["reason"] == "direction_ambiguous" and skips[0]["auto_detected"] is False
    assert {(c["dx"], c["dy"]) for c in skips[0]["candidates"]} == {(10, 5), (-10, -5)}
    assert "(10,5)" in logs[0] and "(-10,-5)" in logs[0]


def test_b8_manual_offset_still_applies_and_is_labelled_manual(M, tmp_path):
    items, skips, _ = run_b8(M, tmp_path, "double_10_5", {"b8_dx": 10, "b8_dy": 5})
    assert skips == [] and len(items) == 1
    m = items[0]["metrics"]
    assert (m["dx"], m["dy"]) == (10, 5)
    assert m["source"] == "manual" and m["auto_detected"] is False and m["confidence"] is None
    assert m["mean_level_change"] < 0
    # a manual offset on a clip with no ghost is the user's call: applied, not second-guessed
    items, skips, _ = run_b8(M, tmp_path / "again", "plain", {"b8_dx": 7, "b8_dy": 2})
    assert items[0]["metrics"]["source"] == "manual"


def test_job_manifest_records_a_skipped_b8_and_a_manual_one(M, client, tmp_path):
    video = write_video(M, tmp_path / "wall.avi", 12, 10.0)
    manifest = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B8_GHOST_DECONV"])
    b8 = [a for a in manifest["artifacts"] if a["branch"] == "B8_GHOST_DECONV"]
    skips = manifest["branch_skips"]
    if b8:  # the synthetic wall happened to give evidence: it must then be recorded as automatic
        assert b8[0]["metrics"]["source"] == "automatic" and b8[0]["metrics"]["auto_detected"] is True
        assert skips == []
    else:
        assert [s["branch"] for s in skips] == ["B8_GHOST_DECONV"]
        assert skips[0]["auto_detected"] is False and skips[0]["reason"]
    manual = run_job(client, video, ["B1_HOMOGRAPHY_RPCA", "B8_GHOST_DECONV"], params={"b8_dx": 5, "b8_dy": 3})
    m = [a for a in manual["artifacts"] if a["branch"] == "B8_GHOST_DECONV"][0]["metrics"]
    assert (m["dx"], m["dy"], m["source"], m["auto_detected"]) == (5, 3, "manual", False)
    assert manual["branch_skips"] == []


# ---- engine parity ----------------------------------------------------------------------------------

def node_dump():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    helper = Path(__file__).parent / "helpers" / "ghost_dump.mjs"
    out = subprocess.run([node, str(helper)], capture_output=True, text=True, timeout=900, check=True).stdout
    return json.loads(out)


def test_fixtures_are_identical_in_both_languages():
    js = node_dump()["checksums"]
    for name in gf.CASES:
        assert js[name] == gf.checksum(gf.case_clip(name)), name


def test_python_and_browser_engines_agree_on_offsets_and_deconvolution(M):
    js = node_dump()
    for name in gf.CASES:
        py = M.estimate_ghost(gf.clip_bgr(*gf.CASES[name]))
        jr = js["estimates"][name]
        if py is None:
            assert jr is None, (name, jr)
            continue
        assert jr is not None, name
        assert (py["dx"], py["dy"], py["direction_ambiguous"]) == (jr["dx"], jr["dy"], jr["direction_ambiguous"]), name
        assert py["prominence"] == pytest.approx(jr["prominence"], abs=1e-3)
        assert py["confidence"] == pytest.approx(jr["confidence"], abs=0.01)
    # deconvolution of the same frame with the same offset: within 3/255
    ghosts, blur = gf.CASES["ghost_m12_6"]
    frame = gf.clip_bgr(ghosts, blur)[2]
    out = M._deconvolve_ghost_wiener(frame, -12, 6, 0.22)
    jd = np.array(js["deconvolved"], dtype=np.int16).reshape(out.shape[:2])
    assert int(np.abs(out[:, :, 0].astype(np.int16) - jd).max()) <= 3
