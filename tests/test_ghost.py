"""Task 18: ghost detection (estimate_ghost) and B8 deconvolution, with the fixtures of ghost_fixture.py.

The audit's findings these tests pin: blurred and textured scenes without a ghost "detected" one at 4 px,
real ghosts were missed on blurred scenes, the sign of the offset was lost ((-12, 6) came back (12, -6)),
and B8 auto mode applied a filter and reported auto_detected true with no evidence."""

import functools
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
    return M.estimate_ghost(gf.case_bgr(name), details=details, **kw), details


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
    assert details["reason"] in (
        "no_peak", "no_local_maximum", "ambiguous_weak", "competing_peaks", "periodic_structure"
    )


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
    frames = gf.case_bgr("ghost_m12_6")
    one = M.estimate_ghost(frames[3])
    many = M.estimate_ghost(frames)
    assert (one["dx"], one["dy"]) == (many["dx"], many["dy"]) == (-12, 6)
    assert one["frames_used"] == 1 and many["frames_used"] == 8
    gray = M.estimate_ghost(gf.case_clip("ghost_m12_6"))
    assert (gray["dx"], gray["dy"]) == (-12, 6)


def test_flat_and_tiny_frames_are_none_with_a_reason(M):
    d = {}
    assert M.estimate_ghost([np.full((120, 160, 3), 90, np.uint8)] * 4, details=d) is None
    assert d["reason"] == "flat_frames"
    assert M.estimate_ghost([np.zeros((30, 30, 3), np.uint8)], details=d) is None
    assert d["reason"] == "frame_too_small"


def test_mask_restricts_the_analysed_region(M):
    frames = gf.case_bgr("ghost_12_6")
    mask = np.zeros(frames[0].shape[:2], bool)
    mask[20:220, 20:300] = True
    r = M.estimate_ghost(frames, mask=mask)
    assert r is not None and (r["dx"], r["dy"]) == (12, 6)
    tiny = np.zeros_like(mask)
    tiny[:10, :10] = True
    d = {}
    assert M.estimate_ghost(frames, mask=tiny, details=d) is None
    assert d["reason"] == "mask_too_small"


# ---- hostile scenes: edges, lattices, windows (the Task 18 review) --------------------------------

HOSTILE = [k for k in gf.NO_GHOST if k.startswith(("edges", "lattice", "window"))]


@pytest.mark.parametrize("name", HOSTILE)
def test_edge_lattice_and_window_scenes_without_a_ghost_give_none(M, name):
    r, details = est(M, name)
    assert r is None, (name, r)
    assert details["reason"] in ("periodic_structure", "competing_peaks", "no_peak", "residual_not_removed", "sparsity_not_improved")


def test_zero_false_detections_over_all_no_ghost_fixtures(M):
    assert len(gf.NO_GHOST) == 13
    assert [k for k in gf.NO_GHOST if est(M, k)[0] is not None] == []


@pytest.mark.parametrize("name", ["edges_ghost_12_6", "edges_ghost_m12_6", "mild_lattice_ghost_12_6", "lattice_16_ghost_12_6"])
def test_a_real_ghost_on_a_hostile_scene_is_none_or_exact_never_another_offset(M, name):
    r, details = est(M, name)
    if r is None:
        assert details["reason"]
    else:
        assert (r["dx"], r["dy"]) == gf.TRUE_OFFSET[name] or r["direction_ambiguous"]
        if r["direction_ambiguous"]:
            assert gf.TRUE_OFFSET[name] in {(c["dx"], c["dy"]) for c in r["candidates"]}


def test_ambiguous_result_carries_no_confidence_and_a_residual_is_recorded_for_applied_ones(M):
    amb, _ = est(M, "double_10_5")
    assert amb["direction_ambiguous"] is True and amb["confidence"] is None
    ok, _ = est(M, "ghost_12_6")
    assert abs(ok["residual"]) <= 0.1 * ok["peak"]


def test_pre_analysis_reports_periodic_structure_as_no_ghost(M):
    frames = gf.case_clip("lattice_8")
    g = M.compute_ghosting_metrics(np.repeat(frames[0][:, :, None], 3, axis=2), frames)
    assert g["detected"] is False and g["reason"] in ("periodic_structure", "competing_peaks")


def test_b8_on_a_lattice_writes_nothing_and_the_reason_says_a_faint_ghost_can_be_missed(M, tmp_path):
    items, skips, logs = run_b8(M, tmp_path, "lattice_8")
    assert items == [] and skips[0]["auto_detected"] is False
    assert "faint or soft ghost can go undetected" in logs[0]


def test_engine_notes_say_the_pre_analysis_pixels_differ(M):
    assert any("rectified ROI" in n and "masks it" in n for n in M.ENGINE_NOTES)


# ---- pre-analysis ---------------------------------------------------------------------------------

def test_pre_analysis_uses_the_same_estimator_in_2d(M):
    frames = gf.case_clip("ghost_m12_6")
    g = M.compute_ghosting_metrics(np.repeat(frames[0][:, :, None], 3, axis=2), frames)
    assert g["detected"] is True and (g["dx"], g["dy"]) == (-12, 6)
    assert g["direction_ambiguous"] is False and g["confidence"] > 0.5
    plain = gf.case_clip("blur2_plain")
    g = M.compute_ghosting_metrics(np.repeat(plain[0][:, :, None], 3, axis=2), plain)
    assert g["detected"] is False and g["dx"] is None and g["reason"]


# ---- B8 -------------------------------------------------------------------------------------------

def run_b8(M, tmp_path, name, params=None):
    skips, logs = [], []
    items = M.run_b8_ghost_deconv(
        gf.case_bgr(name), tmp_path / "b8", params or {}, fps=10.0, skips=skips, log=logs.append
    )
    return items, skips, logs


def test_b8_automatic_applies_the_signed_offset_and_records_evidence(M, tmp_path):
    items, skips, _ = run_b8(M, tmp_path, "ghost_m12_6")
    assert skips == [] and len(items) == 1
    m = items[0]["metrics"]
    assert (m["dx"], m["dy"]) == (-12, 6)
    assert m["source"] == "automatic" and m["auto_detected"] is True
    assert 0.0 < m["confidence"] < 1.0 and m["direction_ambiguous"] is False
    # alpha is the amplitude measured from the autocorrelation peak ("Auto alpha"), not the 0.22 slider default
    assert m["alpha_source"] == "estimated" and m["alpha"] == pytest.approx(m["estimate"]["alpha_est"], abs=1e-6)
    # measured: the filter lowers levels by roughly a / (1 + a)
    a = m["alpha"]
    assert abs(m["mean_level_change"] + a / (1 + a)) < 0.06


def test_b8_alpha_auto_off_keeps_the_slider_value(M, tmp_path):
    items, skips, _ = run_b8(M, tmp_path, "ghost_m12_6", {"b8_alpha_auto": False, "b8_alpha": 0.3})
    m = items[0]["metrics"]
    assert m["alpha"] == 0.3 and m["alpha_source"] == "manual"


def test_ring_grows_with_width_but_is_capped(M):
    assert [M.ghost_ring_hi(w) for w in (96, 480, 560, 640, 2000)] == [24, 24, 28, 32, 48]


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

@functools.lru_cache(maxsize=1)
def node_dump():
    """The browser engine's fixtures, offsets and sign test (one Node run, about 15 s; the output is deterministic, so the
    three tests that read it share it)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    helper = Path(__file__).parent / "helpers" / "ghost_dump.mjs"
    out = subprocess.run([node, str(helper)], capture_output=True, text=True, timeout=900, check=True).stdout
    return json.loads(out)


@pytest.mark.slow
def test_fixtures_are_identical_in_both_languages():
    js = node_dump()["checksums"]
    for name in gf.CASES:
        assert js[name] == gf.checksum(gf.case_clip(name)), name


@pytest.mark.slow
def test_python_and_browser_engines_agree_on_offsets_and_deconvolution(M):
    js = node_dump()
    for name in gf.CASES:
        py = M.estimate_ghost(gf.case_bgr(name))
        jr = js["estimates"][name]
        if py is None:
            assert jr is None, (name, jr)
            assert js["details"][name].get("reason") is not None
            continue
        assert jr is not None, name
        assert (py["dx"], py["dy"], py["direction_ambiguous"]) == (jr["dx"], jr["dy"], jr["direction_ambiguous"]), name
        assert py["prominence"] == pytest.approx(jr["prominence"], abs=1e-3)
        if py["confidence"] is None:
            assert jr["confidence"] is None
        else:
            assert py["confidence"] == pytest.approx(jr["confidence"], abs=0.01)
    # deconvolution of the same frame with the same offset: within 3/255
    frame = gf.case_bgr("ghost_m12_6")[2]
    out = M._deconvolve_ghost_wiener(frame, -12, 6, 0.22)
    jd = np.array(js["deconvolved"], dtype=np.int16).reshape(out.shape[:2])
    assert int(np.abs(out[:, :, 0].astype(np.int16) - jd).max()) <= 3


@pytest.mark.slow
def test_sign_test_arithmetic_is_identical_in_both_engines(M):
    """The review's lattice case split the engines because the Wiener sign test padded differently
    (power of two in the browser, unpadded in Python). The deconvolved planes now agree."""
    js = node_dump()["sign_test"]
    plane = gf.case_clip("lattice_16")[0].astype(np.float64)
    for sgn, key in ((1, "positive"), (-1, "negative")):
        dec = M._ghost_wiener_plane(plane, 0, sgn * 24, 0.3)
        l1, l2 = M._gradient_sparsity(dec, None)
        assert l1 / l2 ** 0.5 == pytest.approx(js[key], rel=1e-6), key


def test_ring_follows_the_frame_not_the_640_px_crop(M):
    """Audit 2026-12-23: the ring was sized from the analysed crop (at most 640 px wide), so it never passed 32 px and a
    thick pane on a 720p or 1080p clip (ghost of 40 px) could not be found automatically."""
    import ghost_fixture as F

    frames = F.clip_bgr(((40, 10, 35),), 0, n=8, w=1280, h=720)
    est = M.estimate_ghost(frames)
    assert est is not None and (abs(est["dx"]), abs(est["dy"])) == (40, 10), est
