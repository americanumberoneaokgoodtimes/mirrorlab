"""Preview mode: faster, clearly non-forensic, and never exportable as evidence."""
from conftest import run_job, write_video


def test_preview_job_is_labelled_capped_and_not_bundleable(M, client, tmp_path):
    video = write_video(M, tmp_path / "c.avi", 14, 15, w=160, h=120)
    man = run_job(client, video, ["B1_HOMOGRAPHY_RPCA"], params={"preview": True})
    assert man["mode"] == "preview"
    assert "NON-FORENSIC PREVIEW" in man["preview_note"]
    assert man["parameters"]["analysis_res"] == "960" and man["parameters"]["b1_subpixel"] is False
    assert man["artifacts"] and all(a["tier"] == "EXPLORATORY" and a["metrics"]["preview"] is True for a in man["artifacts"])
    run_root = M.RUNS_DIR / man["run_id"]
    assert not (run_root / "manifest.json").exists(), "a preview must not seal the run manifest"
    assert (run_root / "02_jobs" / man["job_id"] / "manifest.json").is_file()
    res = client.get(f"/api/runs/{man['run_id']}/bundle.zip")
    assert res.status_code == 409 and "preview" in res.text.lower()
    assert client.get(f"/api/runs/{man['run_id']}/bundle.zip?scope=all").status_code == 409


def test_forensic_job_after_a_preview_still_bundles_and_keeps_forensic_tiers(M, client, tmp_path):
    video = write_video(M, tmp_path / "c.avi", 14, 15, w=160, h=120)
    prev = run_job(client, video, ["B1_HOMOGRAPHY_RPCA"], params={"preview": True})
    # a second job on the same run
    res = client.post("/api/run", json={"run_id": prev["run_id"], "roi_quad": prev["roi_quad"], "branches": ["B1_HOMOGRAPHY_RPCA"], "params": {}})
    assert res.status_code == 200, res.text
    job_id = res.json()["job_id"]
    import time
    for _ in range(600):
        st = client.get(f"/api/jobs/{job_id}").json()
        if st["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.2)
    assert st["status"] == "completed", st
    man = st.get("manifest") or {}
    assert man.get("mode", "forensic") == "forensic"
    assert (M.RUNS_DIR / prev["run_id"] / "manifest.json").is_file()
    assert client.get(f"/api/runs/{prev['run_id']}/bundle.zip").status_code == 200
    assert client.get(f"/api/runs/{prev['run_id']}/bundle.zip?scope=all").status_code == 409, "the earlier preview job blocks scope=all"


def test_forensic_manifest_says_so(M, client, tmp_path):
    video = write_video(M, tmp_path / "c.avi", 12, 15, w=160, h=120)
    man = run_job(client, video, ["B11_DARK_ENVELOPE"])
    assert man["mode"] == "forensic" and "preview_note" not in man
