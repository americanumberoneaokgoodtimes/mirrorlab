"""Audit 2026-12-20 (N-04 to N-09, N-11): disk space, parameter ranges, integrity record states, half-failed deletes."""

import errno
import json
import shutil

import pytest

from conftest import run_job, write_video


def _upload(client, M, tmp_path, name="a.avi", n=6):
    video = write_video(M, tmp_path / name, n, 10)
    with video.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": (name, fh, "application/octet-stream")})
    assert res.status_code == 200, res.text
    return res.json(), video


# ---- N-06: parameter ranges -------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "params",
    [
        {"frame_step": 0}, {"frame_step": -5}, {"frame_step": 31}, {"b1_frames": -3}, {"b4_sharp": 1e9},
        {"b10_gain": 1e12}, {"b9_sensitivity": 0}, {"b1_lambda": -1}, {"b11_percentile": 90},
        {"b1_anchor": "sideways"}, {"analysis_res": "4k"}, {"sampling_mode": "random"}, {"b6_candidate": "b9"},
        {"b12_view": "uv"}, {"b7_mode": "x"}, {"b10_band": "ultra"}, {"b3_ckpt": "../../evil.pth"}, {"b4_sharp": True},
    ],
)
def test_out_of_range_params_are_refused(M, client, tmp_path, params):
    analyzed, _ = _upload(client, M, tmp_path)
    body = {"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"],
            "branches": ["B1_HOMOGRAPHY_RPCA"], "params": params}
    res = client.post("/api/run", json=body)
    assert res.status_code == 422, res.text
    assert next(iter(params)) in res.text


def test_every_value_the_page_sends_is_accepted(M, client, tmp_path):
    analyzed, _ = _upload(client, M, tmp_path)
    page = {
        "b1_frames": 0, "frame_step": 3, "sampling_mode": "autofit", "adjust_fps": True, "b1_clahe": 3.2,
        "b1_lambda": 1.0, "b1_anchor": "auto", "analysis_res": "native", "b2_gain": 1.8, "b2_planes": True,
        "b2_plane_thresh": 1, "b3_ckpt": "SDSD_indoor.pth", "b1_subpixel": True, "gpu_mode": "off", "b3_gamma": 1.35,
        "b4_sharp": 0, "b5_strength": 0.75, "b6_candidate": "auto", "b7_mode": "dstretch", "b7_boost": 2.2,
        "b8_dx": 0, "b8_dy": 0, "b8_alpha_auto": True, "b8_alpha": 0.22, "b9_sensitivity": 1.3, "b10_band": "mid",
        "b10_gain": 8, "b11_percentile": 10, "b12_view": "ir_magenta", "b12_boost": 3, "preview": False,
        "source_fps": 15, "source_fps_origin": "user",
    }
    req = M.RunRequest(run_id=analyzed["run_id"], roi_quad=analyzed["analysis"]["roi_quad"],
                       branches=["B1_HOMOGRAPHY_RPCA"], params=page)
    assert req.params["frame_step"] == 3


# ---- N-04: disk space ---------------------------------------------------------------------------------------------

def test_upload_is_refused_when_the_disk_is_nearly_full(M, client, tmp_path, monkeypatch):
    monkeypatch.setattr(M.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 10**12 - 100 * 1024**2, 100 * 1024**2))
    video = write_video(M, tmp_path / "a.avi", 4, 10)
    with video.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": ("a.avi", fh, "application/octet-stream")})
    assert res.status_code == 507, res.text
    assert "disk space" in res.text
    assert not any(p for p in M.RUNS_DIR.iterdir() if p.is_dir())


def test_disk_full_while_storing_is_a_507_and_keeps_nothing(M, client, tmp_path, monkeypatch):
    def full(src, dst):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(M, "_store_upload", full)
    video = write_video(M, tmp_path / "a.avi", 4, 10)
    with video.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": ("a.avi", fh, "application/octet-stream")})
    assert res.status_code == 507, res.text
    assert not any(p for p in M.RUNS_DIR.iterdir() if p.is_dir())


def test_run_is_refused_when_the_disk_is_nearly_full(M, client, tmp_path, monkeypatch):
    analyzed, _ = _upload(client, M, tmp_path)
    monkeypatch.setattr(M.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 10**12 - 1024, 1024))
    res = client.post("/api/run", json={"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"],
                                         "branches": ["B1_HOMOGRAPHY_RPCA"]})
    assert res.status_code == 507, res.text


def test_health_reports_free_disk(client):
    body = client.get("/api/health").json()
    assert body["disk_free_gb"] is None or body["disk_free_gb"] > 0
    assert body["disk_reserve_gb"] > 0


# ---- N-05: a prune that cannot succeed prunes nothing --------------------------------------------------------------

def test_prune_that_cannot_reach_the_limit_deletes_nothing(M, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setattr(M, "RUNS_DIR", runs)
    monkeypatch.setattr(M, "QUOTA_ACTION", "prune")
    monkeypatch.setattr(M, "MAX_RUNS_GB", 100 / 1024)  # 100 MB
    for name, mb in (("20260101_000000_aaaaaaaa", 30), ("20260102_000000_bbbbbbbb", 30), ("20260103_000000_cccccccc", 150)):
        src = runs / name / "00_source"
        src.mkdir(parents=True)
        (src / "x.bin").write_bytes(b"\0" * (mb * 1024 * 1024))
    with pytest.raises(M.HTTPException) as err:
        M._enforce_runs_disk_quota("20260103_000000_cccccccc")
    assert err.value.status_code == 507
    assert (runs / "20260101_000000_aaaaaaaa").exists() and (runs / "20260102_000000_bbbbbbbb").exists()


def test_prune_that_can_succeed_still_prunes_the_oldest(M, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setattr(M, "RUNS_DIR", runs)
    monkeypatch.setattr(M, "QUOTA_ACTION", "prune")
    monkeypatch.setattr(M, "MAX_RUNS_GB", 100 / 1024)
    for name, mb in (("20260101_000000_aaaaaaaa", 40), ("20260102_000000_bbbbbbbb", 40), ("20260103_000000_cccccccc", 40)):
        src = runs / name / "00_source"
        src.mkdir(parents=True)
        (src / "x.bin").write_bytes(b"\0" * (mb * 1024 * 1024))
    import os
    os.utime(runs / "20260101_000000_aaaaaaaa", (1, 1))
    pruned = M._enforce_runs_disk_quota("20260103_000000_cccccccc")
    assert pruned == ["20260101_000000_aaaaaaaa"]


# ---- N-07: integrity record states -----------------------------------------------------------------------------------

def test_damaged_integrity_record_refuses_the_job(M, client, tmp_path):
    analyzed, _ = _upload(client, M, tmp_path)
    run_dir = M.RUNS_DIR / analyzed["run_id"]
    (run_dir / M.SOURCE_INTEGRITY_FILE).write_text("{ not json")
    res = client.post("/api/run", json={"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"],
                                         "branches": ["B1_HOMOGRAPHY_RPCA"]})
    job = client.get(f"/api/jobs/{res.json()['job_id']}").json()
    import time
    for _ in range(200):
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
        job = client.get(f"/api/jobs/{res.json()['job_id']}").json()
    assert job["status"] == "error" and "RECORD DAMAGED" in job["error"]


def test_missing_record_runs_but_is_warned_about(M, client, tmp_path):
    analyzed, video = _upload(client, M, tmp_path)
    (M.RUNS_DIR / analyzed["run_id"] / M.SOURCE_INTEGRITY_FILE).unlink()
    res = client.post("/api/run", json={"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"],
                                         "branches": ["B1_HOMOGRAPHY_RPCA"]})
    import time
    job_id = res.json()["job_id"]
    for _ in range(400):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "completed", job["error"]
    m = job["manifest"]
    assert m["source_integrity"]["status"] == "unverified" and m["source_integrity"]["record_state"] == "record_missing"
    assert any("unverified" in w for w in m["warnings"])


# ---- N-08: routes that read the source verify it ---------------------------------------------------------------------

def _corrupt_source(M, run_id):
    src = next((M.RUNS_DIR / run_id / "00_source").glob("*"))
    data = bytearray(src.read_bytes())
    data[len(data) // 2] ^= 0xFF
    src.write_bytes(bytes(data))


def test_window_export_records_a_fresh_hash(M, client, tmp_path):
    analyzed, _ = _upload(client, M, tmp_path)
    body = {"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"], "rectify": True}
    res = client.post("/api/export_window_video", json=body)
    assert res.status_code == 200, res.text
    rec = json.loads((M.RUNS_DIR / analyzed["run_id"] / res.json()["rel_path"]).with_suffix(".json").read_text())
    assert rec["source_sha256_at_export"] == rec["source_sha256"]
    assert rec["source_integrity_status"] == "verified"


@pytest.mark.parametrize("route", ["/api/export_window_video", "/api/reanalyze_roi", "/api/reimport_range"])
def test_routes_refuse_a_source_that_changed(M, client, tmp_path, route):
    analyzed, _ = _upload(client, M, tmp_path)
    _corrupt_source(M, analyzed["run_id"])
    body = {"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"]}
    res = client.post(route, json=body)
    assert res.status_code == 409, res.text
    assert "MISMATCH" in res.text


# ---- N-09: half-failed deletes -------------------------------------------------------------------------------------

def test_failed_delete_is_logged_as_failed_and_swept_later(M, client, tmp_path, monkeypatch):
    analyzed, _ = _upload(client, M, tmp_path)
    run_id = analyzed["run_id"]
    real = shutil.rmtree
    monkeypatch.setattr(M.shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(OSError("busy")))
    res = client.delete(f"/api/runs/{run_id}")
    assert res.status_code == 500 and "could not be fully deleted" in res.text
    log = (M.RUNS_DIR / "deletions.log").read_text()
    assert "FAILED" in log and run_id in log
    assert any(p.name.startswith(".deleting-") for p in M.RUNS_DIR.iterdir())
    monkeypatch.setattr(M.shutil, "rmtree", real)
    assert len(M._sweep_deleting_dirs()) == 1
    assert not any(p.name.startswith(".deleting-") for p in M.RUNS_DIR.iterdir())
    assert "sweep_completed" in (M.RUNS_DIR / "deletions.log").read_text()


# ---- N-10: the manifest hash is reported -----------------------------------------------------------------------------

def _finish(client, job_id):
    import time
    for _ in range(600):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_job_reports_the_sha256_of_the_manifest_it_sealed(M, client, tmp_path):
    import hashlib
    analyzed, _ = _upload(client, M, tmp_path)
    res = client.post("/api/run", json={"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"],
                                         "branches": ["B1_HOMOGRAPHY_RPCA"]})
    job_id = res.json()["job_id"]
    job = _finish(client, job_id)
    assert job["status"] == "completed", job["error"]
    run_dir = M.RUNS_DIR / analyzed["run_id"]
    sha = hashlib.sha256((run_dir / "manifest.json").read_bytes()).hexdigest()
    assert job["manifest_sha256"] == sha
    assert hashlib.sha256((run_dir / "02_jobs" / job_id / "manifest.json").read_bytes()).hexdigest() == sha
    assert any(sha in line for line in job["logs"])
    M.JOBS.clear()  # a restart: the recovered job reports the same hash
    assert client.get(f"/api/jobs/{job_id}").json()["manifest_sha256"] == sha


# ---- N-02: active jobs can be listed -----------------------------------------------------------------------------------

def test_active_jobs_listing(M, client):
    with M.JOBS_LOCK:
        M.JOBS["aaaa1111"] = {"job_id": "aaaa1111", "run_id": "r1", "status": "running", "progress": 40, "logs": ["B2 flow"]}
        M.JOBS["bbbb2222"] = {"job_id": "bbbb2222", "run_id": "r1", "status": "completed", "progress": 100, "logs": []}
        M.JOBS["cccc3333"] = {"job_id": "cccc3333", "run_id": "r2", "status": "queued", "progress": 2, "logs": []}
    try:
        active = client.get("/api/jobs?active=1").json()["jobs"]
        assert {j["job_id"] for j in active} == {"aaaa1111", "cccc3333"}
        assert next(j for j in active if j["job_id"] == "aaaa1111")["last_log"] == "B2 flow"
        assert len(client.get("/api/jobs").json()["jobs"]) >= 3
    finally:
        with M.JOBS_LOCK:
            for k in ("aaaa1111", "bbbb2222", "cccc3333"):
                M.JOBS.pop(k, None)


# ---- N-12 ------------------------------------------------------------------------------------------------------------------

def test_indexed_frames_reads_on_demand(M):
    class Counting:
        def __init__(self):
            self.reads = []
        def __getitem__(self, i):
            self.reads.append(i)
            return i * 10
        def __len__(self):
            return 100
    base = Counting()
    view = M.IndexedFrames(base, [3, 50, 99])
    assert len(view) == 3 and bool(view) and base.reads == []
    assert view[1] == 500 and base.reads == [50]
    assert list(view) == [30, 500, 990]
